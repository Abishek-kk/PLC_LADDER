"""Checks every equation before a rung may be drawn from it.

The equations are treated as one PLC scan: solved top to bottom, a bit read before its own
equation still has the value of the previous scan. What each output must do is derived again
from the IR and the sequence plan, and the checks search for signal values that break it. The
search is exact, so a check that passes holds for every combination of signals.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Mapping

from .boolean_engine import OFF_ACTIONS, Equation, Role, edge_memory, expand_edges, output_targets
from .expressions import (
    FALSE, TRUE, CounterDone, Edge, Equal, Expression, Memory, NotEqual, TimerDone, all_of, any_of, satisfying_values,
    evaluate_partly, literal, negate, paths, signals, substitute, to_text,
)
from .ir import TimerType
from .program_ir import ActionType, ProgramIR, trigger_expression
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
    for plan in plans:
        _check_sequence(ir, scan, plan, report)
    for device in [d for d in output_targets(ir) if d in driven and d not in managed]:
        _check_device(ir, scan, device, report)
        _check_meaning(ir, device, report)
        _check_reachable(scan, device, managed, report)
    return report


# ── References ──

def _check_references(ir: ProgramIR, equations: list[Equation], report: LogicReport) -> None:
    """Every signal must be a device of the IR or a bit, timer or counter that one of the equations drives."""
    devices = {d.id for d in ir.devices}
    bits = {e.target for e in equations if e.role == Role.MEMORY}
    done = {e.timer.id for e in equations if e.timer and e.role == Role.MEMORY}

    seen: set[str] = set()
    for e in equations:
        if e.target in seen:
            report.fail(outputs_using(e.target, equations), f"{e.target} would be driven by two rungs.")
        seen.add(e.target)
        if e.role == Role.OUTPUT and e.target not in devices:
            report.fail([e.target], f"{e.target} is not a device of these instructions.")
        for s in signals(all_of([e.condition, e.counter.reset]) if e.counter and e.counter.reset else e.condition):
            known = done if isinstance(s, (TimerDone, CounterDone)) else devices if s.op in ("DEVICE", "EDGE") else bits
            if s.id not in known or isinstance(s, Edge) and edge_memory(s)[0].id not in bits:
                report.fail(outputs_using(e.target, equations), f"its logic refers to {to_text(s)}, which does not exist.")


def outputs_using(target: str, equations: list[Equation]) -> list[str]:
    """The outputs whose behaviour depends on the given bit or output, directly or through other bits."""
    read = {e.target: {s.id for x in (e.condition, e.counter and e.counter.reset) if x for s in signals(expand_edges(x))}
            for e in equations}
    found, size = {target}, 0
    while size < len(found):
        size = len(found)
        found |= {e.timer.id for e in equations if e.timer and e.target in found}
        found |= {t for t, names in read.items() if names & found}
    return [e.target for e in equations if e.target in found and e.role == Role.OUTPUT]


# ── One scan ──

class Scan:
    """What the equations do in one scan. `X` is a bit after the scan, `X'` the same bit before it."""

    def __init__(self, equations: list[Equation]):
        self.equations = {e.target: e for e in equations}
        self._position = {e.target: i for i, e in enumerate(equations)}
        self._timer_bit = {e.timer.id: e.target for e in equations if e.timer and e.role == Role.MEMORY}
        edges = {edge_memory(s)[0].id for e in equations for s in signals(e.condition) if isinstance(s, Edge)}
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
            bit = self._timer_bit.get(s.id, s.id) if isinstance(s, TimerDone) else s.id
            if bit in self._position:
                seen[s.key] = Memory(id=before(bit) if self._position[bit] >= position else bit)
        return substitute(e, seen) if seen else e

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


# ── Outputs with logic of their own ──

@dataclass
class _Asked:
    """What the IR asks of one output, read without looking at its equation."""
    start: Expression | None
    held: bool
    blocks: list[tuple[str, Expression]]  # what the user calls it, when it applies

    @classmethod
    def of(cls, ir: ProgramIR, device: str) -> _Asked:
        def when(op) -> Expression:
            return trigger_expression(ir, ir.device_trigger(op))
        starts = ir.operations_on(device, ActionType.TURN_ON)
        state = ir.on_state(device)
        gates = {gate.id for o in starts if (gate := ir.timer_of(o) or ir.counter_of(o))}
        blocks = [(o.trace.normalized, when(o)) for o in ir.operations
                  if o.trigger and (o.target == device and o.action in (*OFF_ACTIONS, ActionType.INHIBIT)
                                    or o.target in gates and o.action == ActionType.RESET)]
        if state and state.while_conditions:
            level = trigger_expression(ir, state.while_conditions)
            blocks.append((f"run only while {to_text(level)}", negate(level)))
        return cls(any_of(when(o) for o in starts) if starts else None, bool(state and state.held), blocks)


def _check_device(ir: ProgramIR, scan: Scan, device: str, report: LogicReport) -> None:
    asked = _Asked.of(ir, device)
    e = scan.equations[device]
    operations = ir.operations_on(device)
    timer = next((t for o in operations if (t := ir.timer_of(o))), None)
    if (timer.id, timer.preset) != (e.timer.id, e.timer.preset) if timer and e.timer else timer or e.timer:
        report.fail([device], "its logic does not wait for the delay that was asked for.")
        return
    counter = next((c for o in operations if (c := ir.counter_of(o))), None)
    if (counter and (counter.id, counter.type, counter.preset)) != (
            e.counter and (e.counter.id, e.counter.type, e.counter.preset)):
        report.fail([device], "its logic does not wait for the count that was asked for.")
        return
    if e.counter:
        _check_counter(scan, device, asked, report)
        return

    # A delayed output is enabled by its own condition or by a bit that remembers the start signal.
    remembered = e.timer and isinstance(e.start, Memory) and e.start.id
    control = remembered or device
    if remembered:
        broken = scan.find(NotEqual(left=Memory(id=enabled(device)), right=Memory(id=remembered)))
        if broken:
            report.fail([device], f"its delay does not follow {remembered} ({example(broken)}).")
            return
    value = Memory(id=enabled(device) if e.timer and not remembered else control)

    for name, when in asked.blocks:
        broken = scan.find(all_of([scan.read_by(when, control), value]))
        if broken:
            report.fail([device], f"'{name}' does not switch it off in every branch ({example(broken)}).")
            return
    may_run = all_of(negate(scan.read_by(when, control)) for _, when in asked.blocks)
    # Without any start command the rung only shows when the output must be off; the IR validator says so.
    shows_stop_only = not asked.held or e.timer
    started = scan.read_by(asked.start, control) if asked.start else TRUE if shows_stop_only else FALSE
    was_on = Memory(id=before(control)) if asked.held or remembered else FALSE
    broken = scan.find(all_of([value, negate(any_of([started, was_on]))]))
    if broken:
        report.fail([device], f"it could switch on without its start condition ({example(broken)}).")
        return
    broken = scan.find(all_of([negate(value), any_of([started, was_on]), may_run]))
    if broken:
        report.fail([device], f"it would stay off although it should be on ({example(broken)}).")


def _check_counter(scan: Scan, device: str, asked: _Asked, report: LogicReport) -> None:
    """It counts what was asked for; once the count is reached the output is on, except while it is reset."""
    output, reached = Memory(id=device), Memory(id=f"{device} elapsed")
    reset = any_of(scan.read_by(when, device) for _, when in asked.blocks)
    resets = " and ".join(f"'{name}'" for name, _ in asked.blocks)
    for wrong, reason in (
            (NotEqual(left=Memory(id=enabled(device)), right=scan.read_by(asked.start or TRUE, device)),
             "its counter does not count what was asked for"),
            (all_of([reset, output]), f"{resets} does not set its counter back"),
            (all_of([reached, negate(reset), negate(output)]), "it would stay off after the count")):
        broken = scan.find(wrong)
        if broken:
            report.fail([device], f"{reason} ({example(broken)}).")
            return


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


def _check_meaning(ir: ProgramIR, device: str, report: LogicReport) -> None:
    """Conditions that were generated as asked, but cannot be what was meant."""
    asked = _Asked.of(ir, device)
    if not asked.start or asked.start == TRUE:
        return
    start = expand_edges(asked.start)
    blocks = [(name, expand_edges(when)) for name, when in asked.blocks]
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
    counter = next((c for o in ir.operations_on(device) if (c := ir.counter_of(o))), None)
    if counter and not asked.blocks:
        report.warnings.append((
            f"The counter of {device} is never reset, so {device} stays on after {counter.preset} counts.",
            "Say what resets it, for example 'Reset the counter when Reset is pressed'."))
    alternatives = paths(asked.start)
    pressed = [{s.id for s, on in p if on and s.op == "DEVICE" and "BUTTON" in s.id} for p in alternatives]
    if asked.held and not asked.blocks and any("STOP_BUTTON" in p and len(p) > 1 for p in pressed):
        report.fail([device], "STOP_BUTTON is part of its start condition, and nothing switches it off again.",
                    f"Say what stops {device}, for example 'until Stop is pressed'.")
        return
    buttons = [[on for s, on in p if s.op == "DEVICE" and "BUTTON" in s.id] for p in alternatives]
    timed = any(ir.timer_of(o) or ir.counter_of(o) for o in ir.operations_on(device))
    if all(True in b for b in buttons) and not asked.held and not timed and ir.operations_on(device, *OFF_ACTIONS):
        report.warnings.append((
            f"{device} runs only while {to_text(asked.start)} is true: the instructions do not say that it keeps running "
            "after the button is released.", "If one press should be enough, add 'and keep it running'."))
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

    halts = [(name, trigger_expression(ir, trigger)) for name, trigger in (("Stop", plan.stop), ("Reset", plan.reset))
             if trigger]
    inhibits = {d: [trigger_expression(ir, o.trigger) for o in ir.operations_on(d, ActionType.INHIBIT) if o.trigger]
                for d in plan.outputs}
    start = trigger_expression(ir, plan.start)
    undisturbed = all_of(negate(scan.ever(when)) for when in [w for _, w in halts] + sum(inhibits.values(), []))
    everything = any_of([bit(run), *(bit(s.id) for s in plan.steps), *map(bit, plan.outputs)])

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
            return all_of([bit(step_id), *others, *map(bit, plan.step(step_id).active_outputs)])

        fresh = {before(plan.bit("START_SEEN")): False, **({before(f"{current.id}_USED"): False} if current else {})}
        for to, when in following:
            # A timer is read by the steps before its own equation, so its value before the scan counts.
            now = scan.read(when, 0) if isinstance(when, TimerDone) else scan.always(when)
            broken = scan.find(all_of([now, undisturbed, negate(reaches(to))]), {**given, **fresh})
            if broken:
                return fail(f"the change from {where} to step {plan.step(to).number} does not happen as planned", broken)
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
