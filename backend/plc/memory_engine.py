"""Memory and Latching Management Engine: what every stored state is for, and when it ends.

It decides nothing about the logic. Whether an output is latched is settled in the IR, and the
equations say how. This module gives every bit an address, describes its whole life (what sets
it, what resets it, what it is after power-up) and searches for states in which something could
stay on, or come on, that nobody asked for.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable, Optional

from .boolean_engine import FIRST_SCAN_DONE, BlockKind, Equation, Role, expand_edges, flash_bit, flash_timers, lock_bit, output_targets
from .boolean_validator import Scan, before, control_of, done_bits, example, outputs_using
from .expressions import FALSE, Memory, TimerDone, all_of, any_of, negate, signals, to_text
from .ir import CounterType, PowerUp, Rung, TimerType
from .program_ir import (
    ActionType, ConditionKind, DeviceRole, MemoryRuleKind, MemoryScope, ProgramIR, SignalState, _Strict, trigger_expression,
)
from .sequence_engine import Implementation, SequencePlan


class MemoryKind(str, Enum):
    LATCHED_OUTPUT = "LATCHED_OUTPUT"  # an output that holds itself on
    RUN_STATE = "RUN_STATE"            # remembers that a device or a sequence was started
    STEP = "STEP"                      # the active step of a sequence
    SIGNAL = "SIGNAL"                  # what an input was before, or that it has been used
    EVENT = "EVENT"                    # on for one scan
    STATUS = "STATUS"                  # shown to people; no rung depends on it
    TIMER = "TIMER"
    COUNTER = "COUNTER"
    SYSTEM = "SYSTEM"


class Lifetime(str, Enum):
    LATCHED = "LATCHED"      # stays on after its set condition has gone, until it is reset
    FOLLOWS = "FOLLOWS"      # worked out again in every scan; it ends with its condition


class MemoryElement(_Strict):
    id: str
    address: str
    kind: MemoryKind
    owner: str                    # the one device, sequence or input it belongs to
    purpose: str
    lifetime: Lifetime
    set_when: Optional[str]       # None: no instruction sets it, so it stays off
    reset_when: Optional[str]     # None: nothing resets it while the PLC runs
    reset_wins: bool = True       # when both conditions are true in the same scan
    initial: bool = False
    retain: bool = False
    read_by: list[str]            # the bits and outputs whose logic uses it
    rungs: list[int] = []
    operations: list[str]
    instructions: list[str]       # the original statements it comes from


class MemoryMap(_Strict):
    elements: list[MemoryElement] = []
    power_up: PowerUp = PowerUp.INITIAL_VALUES
    declarations: str = ""             # IEC 61131-3 variable declarations: initial values and retention
    restarts_by_itself: list[str] = []  # outputs that can come on when power returns, without a new command


@dataclass
class MemoryReport:
    failures: dict[str, tuple[str, str]] = field(default_factory=dict)  # output -> (reason, suggestion)
    warnings: list[tuple[str, str]] = field(default_factory=list)

    def fail(self, outputs: Iterable[str], reason: str, suggestion: str = "") -> None:
        for output in outputs:
            self.failures.setdefault(output, (reason, suggestion))


# ── Allocation ──

def allocate(equations: Iterable[Equation]) -> dict[str, str]:
    """One address for every internal bit, in the order of the rungs. No bit serves two purposes."""
    bits = dict.fromkeys(e.target for e in equations if e.role == Role.MEMORY)
    return {bit: f"M{i}" for i, bit in enumerate(bits)}


def _owner(e: Equation, plans: list[SequencePlan], followers: dict[str, str]) -> str:
    plan = next((p for p in plans if e.target.startswith(f"{p.id}_")), None)
    if plan:
        return plan.id
    if e.role == Role.OUTPUT or e.target == FIRST_SCAN_DONE:
        return e.target if e.role == Role.OUTPUT else "PLC"
    if e.counter or e.lasting:  # a count and a lasting condition belong to nobody: whoever waits for them only reads them
        return (e.counter or e.timer).id
    return followers.get(e.target) or _edge_input(e.target) or e.target


def _edge_input(bit: str) -> str:
    """The input whose last state the bit remembers for an edge, if it is such a bit."""
    return bit.rsplit("_WAS_", 1)[0] if "_WAS_" in bit else ""


def _followers(equations: list[Equation]) -> dict[str, str]:
    """Stored starts and the outputs of timers -> the one output that they lead to."""
    bits, owner = done_bits(equations), {}
    for e in reversed(equations):
        device = e.target if e.role == Role.OUTPUT else owner.get(e.target)
        for s in [s for x in (e.start, *(b.when for b in e.blocks)) if x and device for s in signals(x)]:
            if isinstance(s, (Memory, TimerDone)):
                owner[bits.get(s.id, s.id)] = device
    return owner


def _readers(equations: list[Equation]) -> dict[str, list[str]]:
    """What is stored -> the equations that use it, other than its own."""
    bit_of = done_bits(equations)
    readers: dict[str, list[str]] = {e.target: [] for e in equations}
    for e in equations:
        parts = [e.condition, *([e.counter.reset] if e.counter and e.counter.reset else [])]
        for name in dict.fromkeys(bit_of.get(s.id, s.id) for p in parts for s in signals(expand_edges(p))):
            if name in readers and name != e.target:
                readers[name].append(e.target)
    return readers


# ── What must hold for every stored state ──

def check_memory(ir: ProgramIR, equations: list[Equation], sequences: Iterable[SequencePlan] = ()) -> MemoryReport:
    """The checks start from any contents of the memory, not only from those that a normal run produces."""
    report = MemoryReport()
    plans = _built(equations, sequences)
    by_target = {e.target: e for e in equations}
    readers = _readers(equations)
    followers = _followers(equations)
    _check_ownership(equations, plans, readers, followers, report)
    scan = Scan(equations)
    asked_to_hold = {s.subject for s in ir.states if s.held}

    for e in [e for e in equations if e.held]:
        now, was = Memory(id=e.target), Memory(id=before(e.target))
        users = [e.target] if e.role == Role.OUTPUT else outputs_using(e.target, equations)
        start = scan.read_by(e.start, e.target) if e.start else FALSE  # as this rung sees it
        if e.start and e.role == Role.MEMORY and scan.find(negate(start)) is None:
            report.fail(users, f"{e.target} would be set all the time, without a command.",
                        f"Say what starts {_owner(e, plans, followers)}.")
        # Without any start command it stays off, which the IR validation already reports.
        if e.start and scan.find(all_of([now, negate(was)])) is None:
            report.fail(users, f"nothing can ever set {e.target}, so it would never switch on.",
                        f"Say what starts {_owner(e, plans, followers)}.")
        runs_on = any(b.kind == BlockKind.TIME for b in e.blocks)  # until its time is over, see `run_on_bit`
        if e.role == Role.OUTPUT and e.target not in asked_to_hold and not runs_on:
            report.fail(users, f"{e.target} would stay on after its start condition has gone, which no instruction asks for.")

    for device in output_targets(ir):
        e = by_target.get(device)
        if e and not any(device in p.outputs for p in plans):
            _check_stop(ir, scan, device, report)
    for plan in plans:
        _check_sequence_memory(ir, scan, plan, report)
    return report


def _built(equations: list[Equation], sequences: Iterable[SequencePlan]) -> list[SequencePlan]:
    driven = {e.target for e in equations}
    return [p for p in sequences if p.implementation == Implementation.STEP_BITS and set(p.outputs) & driven]


def _step_counts(plans: list[SequencePlan]) -> set[str]:
    """The bits of counters that belong to a step."""
    return {f"{s.id}_COUNT" for p in plans for s in p.steps if s.counters}


def _check_ownership(equations: list[Equation], plans: list[SequencePlan], readers: dict[str, list[str]],
                     followers: dict[str, str], report: MemoryReport) -> None:
    """A stored state belongs to one device or one sequence, and serves nobody else."""
    owner = {e.target: _owner(e, plans, followers) for e in equations}
    members = {d: p.id for p in plans for d in p.outputs}
    # What an input was one scan ago, that a count is reached or that a signal has lasted long enough is the same for everybody.
    # All other bits have one user.
    shared = {e.target for e in equations if _edge_input(e.target) or e.lasting or e.counter and e.target not in _step_counts(plans)}
    for e in [e for e in equations if e.role == Role.MEMORY and e.target != FIRST_SCAN_DONE and e.target not in shared]:
        strangers = [r for r in readers[e.target] if members.get(r, owner[r]) != owner[e.target]]
        if strangers:
            users = outputs_using(e.target, equations)
            report.fail(users, f"the memory bit {e.target} would be shared by {' and '.join(sorted({owner[e.target], *strangers}))}, "
                               "so one of them could switch the other.")
        elif not readers[e.target] and not e.target.endswith("_ABORT"):
            concerned = [d for d in members if members[d] == owner[e.target]] or [
                x.target for x in equations if x.role == Role.OUTPUT and owner[e.target] in (x.target, e.target)]
            report.fail(concerned, f"the memory bit {e.target} is set but never used.")


def _check_stop(ir: ProgramIR, scan: Scan, device: str, report: MemoryReport) -> None:
    """Every stop of the device must clear what is stored for it, and there must be one."""
    control = scan.equations[control_of(scan, device)[0]]
    own = scan.equations[device]
    ends = [o for o in ir.operations_on(device, ActionType.TURN_OFF, ActionType.RESET) if ir.signal_trigger(o)]
    for store in [e for e in dict.fromkeys([control, own]) if e.held]:
        # A stop after a delay ends the output itself only when its time is over.
        at_once = [o for o in ends if store is control or not ir.timer_of(o)]
        for o in at_once:
            when = scan.read_by(trigger_expression(ir, ir.signal_trigger(o)), store.target)
            left = scan.find(all_of([when, Memory(id=store.target)]))
            if left:
                report.fail([device], f"'{o.trace.normalized}' would leave {store.target} set ({example(left)}).")
                return
    store = control
    if not store.held:
        return
    cleared = scan.find(all_of([Memory(id=before(store.target)), negate(Memory(id=store.target))]))
    if cleared is None and store.role == Role.MEMORY:
        # A latched output without a stop is reported by the validation of its rung.
        report.warnings.append((
            f"{device} is latched by {store.target}, and no instruction resets it: once started, it runs until the PLC "
            "loses power.", f"Say what stops {device}, for example 'Stop {device.replace('_', ' ').title()} when Stop is pressed'."))


def _check_sequence_memory(ir: ProgramIR, scan: Scan, plan: SequencePlan, report: MemoryReport) -> None:
    """Whatever is left in the steps of an earlier run: without the run bit nothing may be on, and a stop clears it."""
    run = plan.bit("RUN")
    bits = [Memory(id=t) for t, e in scan.equations.items() if t.startswith(f"{plan.id}_STEP") and e.held and not t.endswith("_USED")]
    stored = [Memory(id=run), *bits, *(Memory(id=d) for d in plan.outputs)]
    start = scan.ever(trigger_expression(ir, plan.start))
    stale = scan.find(all_of([negate(start), any_of(stored)]), {before(run): False})
    if stale:
        report.fail(plan.outputs, f"in its sequence, steps left over from an earlier run could switch something on "
                                  f"({example(stale)}).")
    ends = [(name, trigger_expression(ir, trigger)) for name, trigger in (("Stop", plan.stop), ("Reset", plan.reset)) if trigger]
    ends += [("the end of its signal", negate(trigger_expression(ir, plan.runs_while)))] if plan.runs_while else []
    for name, when in ends:
        left = scan.find(all_of([scan.always(when), any_of(stored)]))
        if left:
            report.fail(plan.outputs, f"in its sequence, {name} would not clear every step ({example(left)}).")


# ── Without power ──

def apply_power_rules(ir: ProgramIR, plans: Iterable[SequencePlan], withheld: Iterable[str], report) -> set[str]:
    """The devices whose state, and the counters whose count, must survive a power failure. `report` gets what cannot be done."""
    text = {s.id: s.text for s in ir.statements}
    outputs = [d.id for d in ir.devices if d.role == DeviceRole.OUTPUT and d.id not in set(withheld)]
    plan_of = {d: p for p in plans if p.implementation == Implementation.STEP_BITS for d in p.outputs}
    counted = {d: [c.id for o in ir.operations_on(d, ActionType.TURN_ON) for c in ir.counters_of(o)] for d in outputs}
    counted = {d: found for d, found in counted.items() if found}
    in_steps = {c for p in plan_of.values() for s in p.steps for c in s.counters}
    retained: set[str] = set()
    forgotten: set[str] = set()
    for rule in [r for r in ir.memory_rules if r.kind == MemoryRuleKind.NON_RETAIN]:
        named = rule.devices or (list(counted) if rule.scope == MemoryScope.COUNTER else outputs)
        forgotten |= set(named)
        for d in [d for d in named if d in outputs]:
            level = _starts_without_command(ir, d, plan_of.get(d))
            if level and rule.devices:
                report.withhold(d, f"it must not start by itself after a power failure, but it runs whenever {level} is true.",
                                "Let a button start it, for example 'when Start is pressed'.")
            elif level:
                report.error(f"{d} can start by itself when power returns, because it runs whenever {level} is true.",
                             f"From: \"{text[rule.statement]}\". Let a button start it.")
    for rule in [r for r in ir.memory_rules if r.kind == MemoryRuleKind.RETAIN]:
        def refuse(what: str, why: str) -> None:
            report.error(f"{what} is not kept without power: {why}", f"From: \"{text[rule.statement]}\". The ladder starts "
                                                                     "from off instead.")
        named = rule.devices or outputs
        if rule.scope == MemoryScope.TIMER:
            refuse("The elapsed time of a timer", "the timers of the standard (TON, TOF, TP) begin again after power-up. "
                                                  "A retentive timer is a vendor-specific block, and no PLC has been chosen.")
            continue
        if rule.scope == MemoryScope.SEQUENCE or set(named) & set(plan_of) and rule.scope != MemoryScope.COUNTER:
            refuse("The position in the sequence", "its delays would begin again and the machine may have been moved by "
                                                   "hand, so continuing in the middle is not safe to assume.")
            continue
        def keep_count(counter_id: str) -> None:
            counter = ir.counter(counter_id)
            if counter_id in in_steps:
                refuse(f"The count of {counter.preset}", "it belongs to a step of the sequence, and the sequence begins again "
                                                         "after power-up.")
            elif counter.type == CounterType.CTD:
                refuse(f"The count down from {counter.preset}", "a down counter must be loaded with its first value when the PLC "
                                                               "starts, because it would count as finished otherwise.")
            else:
                retained.add(counter_id)

        if rule.scope == MemoryScope.COUNTER:
            if not ir.counters:
                refuse("The count", "no counter is used.")
            of_devices = [c.id for d in rule.devices for o in ir.operations_on(d) for c in ir.counters_of(o)]
            for counter_id in dict.fromkeys(of_devices or [c.id for c in ir.counters]):
                keep_count(counter_id)
            continue
        for d in named:
            state = ir.on_state(d)
            timed = any(ir.timer_of(o) for o in ir.operations_on(d))
            if d in forgotten:
                refuse(f"The state of {d}", "another instruction says that it must not be kept.")
            elif state and state.held and not timed:
                retained.add(d)
            elif d in counted and not timed:
                for counter_id in counted[d]:
                    keep_count(counter_id)
            elif timed:
                refuse(f"The state of {d}", "it depends on a delay, which begins again after power-up.")
            elif d in rule.devices:
                report.warn(f"{d} has no stored state: it only follows its start condition, also when power returns.",
                            "If it must stay on after its start condition has gone, say 'keep it running'.")
    return retained


def _starts_without_command(ir: ProgramIR, device: str, plan: SequencePlan | None) -> str:
    """The signal that would start the device as soon as the PLC runs: neither a button, nor a change, nor another output."""
    starts = [plan.start] if plan else [ir.signal_trigger(o) for o in ir.operations_on(device, ActionType.TURN_ON)]
    starts = [t.enabled_by for trigger in starts for t in ir.lasting_in(trigger)] or starts
    for trigger in starts:
        for alternative in trigger or [[]]:
            conditions = [ir.condition(c) for c in alternative]
            if not any(c.edge or c.kind == ConditionKind.COUNTER_DONE or "BUTTON" in c.source and c.state == SignalState.ON
                       or ir.device(c.source).role == DeviceRole.OUTPUT and c.state == SignalState.ON for c in conditions):
                return to_text(trigger_expression(ir, [alternative])) if alternative else "the PLC"
    return ""


def restarts_by_itself(equations: list[Equation]) -> list[str]:
    """Outputs that can come on when power returns, without a new command, because their state was kept."""
    kept, bits = {e.target for e in equations if e.retain}, done_bits(equations)
    if not kept:
        return []
    return [e.target for e in equations if e.role == Role.OUTPUT and (
        e.target in kept or {bits.get(s.id, s.id) for s in signals(e.condition)} & kept)]


def check_first_scan(equations: list[Equation]) -> dict[str, str]:
    """After the first scan nothing may be stored, whatever the memory contained. Bit -> what is wrong."""
    if not any(e.target == FIRST_SCAN_DONE for e in equations):
        return {}
    scan = Scan(equations)
    faults = {}
    for e in [e for e in equations if e.held and not e.retain]:
        left = scan.find(Memory(id=e.target), {before(FIRST_SCAN_DONE): False})
        if left:
            faults[e.target] = f"{e.target} could still be set after the first scan ({example(left)})."
    return faults


# ── The map ──

def memory_map(ir: ProgramIR, equations: list[Equation], sequences: Iterable[SequencePlan], rungs: list[Rung],
               power_up: PowerUp = PowerUp.INITIAL_VALUES) -> MemoryMap:
    plans = _built(equations, sequences)
    readers, followers, bits = _readers(equations), _followers(equations), done_bits(equations)
    addresses = {c.name: c.address for r in rungs for c in r.outputs}
    statements = {o.id: o.trace.statements for o in ir.operations}
    elements: list[MemoryElement] = []

    for e in equations:
        own = [r for r in rungs if any(c.name == e.target for c in r.outputs)]
        used = dict.fromkeys(s for o in e.operations for s in statements.get(o, []))
        owner = _owner(e, plans, followers)

        def element(kind: MemoryKind, purpose: str, **parts) -> None:
            elements.append(MemoryElement(**{
                "id": e.target, "address": addresses.get(e.target, ""), "kind": kind, "owner": owner, "purpose": purpose,
                "lifetime": Lifetime.LATCHED if e.held else Lifetime.FOLLOWS, "set_when": _set_when(e.as_drawn(bits)),
                "reset_when": _reset_when(e.as_drawn(bits)), "retain": e.retain and not e.counter, "read_by": readers[e.target],
                "rungs": [r.number for r in own], "operations": list(e.operations), "instructions": list(used), **parts}))

        if e.role == Role.MEMORY or e.held:
            element(*_kind_and_purpose(e, plans, owner))
        block = e.timer or e.counter
        if block:
            address = next((b.name for r in own if (b := r.logic.timer or r.logic.counter)), "")
            measured = to_text(e.condition)
            if e.timer:
                element(MemoryKind.TIMER, f"measures {block.preset:g} s for {e.target}", id=block.id, address=address,
                        lifetime=Lifetime.FOLLOWS, set_when=f"{measured} ({block.type.value})", retain=False, read_by=[e.target],
                        reset_when=f"NOT ({measured})" if block.type == TimerType.TON else "its time is over")
            else:
                counts = f"counts down from {block.preset}" if block.type == CounterType.CTD else f"counts to {block.preset}"
                element(MemoryKind.COUNTER, f"{counts} for {e.target}", id=block.id, address=address,
                        lifetime=Lifetime.LATCHED, set_when=f"each time {measured} becomes true ({block.type.value})", read_by=[e.target],
                        reset_when=to_text(block.reset) if block.reset else None, retain=e.retain)
    return MemoryMap(elements=elements, power_up=power_up, declarations=declarations(elements),
                     restarts_by_itself=restarts_by_itself(equations))


def _set_when(e: Equation) -> str | None:
    if e.target == FIRST_SCAN_DONE:
        return "the end of the first scan"
    if e.held:
        return to_text(e.start) if e.start else None
    return to_text(e.expression)  # of a timer's own bit: that the time is over


def _reset_when(e: Equation) -> str | None:
    if e.held:
        return " OR ".join(to_text(b.when, "OR") for b in e.blocks) or None
    return "loss of power" if e.target == FIRST_SCAN_DONE else "its set condition is no longer true"


def _kind_and_purpose(e: Equation, plans: list[SequencePlan], owner: str) -> tuple[MemoryKind, str]:
    if e.role == Role.OUTPUT:
        return MemoryKind.LATCHED_OUTPUT, f"keeps {e.target} on after its start condition has gone"
    if e.target == FIRST_SCAN_DONE:
        return MemoryKind.SYSTEM, "off only during the first scan after power-up, which clears every other stored state"
    plan = next((p for p in plans if p.id == owner), None)
    if not plan:
        if _edge_input(e.target):
            state = "off" if e.target.endswith("OFF") else "on"
            return MemoryKind.SIGNAL, f"remembers that {owner} was {state} one scan ago, to notice a change"
        if e.counter:
            return MemoryKind.EVENT, f"the count of {e.counter.preset} is reached"
        if e.lasting:
            return MemoryKind.EVENT, f"{to_text(e.condition)} has lasted {e.timer.preset:g} s without a break"
        if e.target == lock_bit(owner):
            return MemoryKind.SIGNAL, (f"remembers that {owner} was stopped while its start signal was there, so that it does not start "
                                       "again until that has ended and come again")
        if e.target == flash_bit(owner):
            return MemoryKind.RUN_STATE, f"on for as long as {owner} is to flash"
        if e.timer and e.timer.id in flash_timers(owner):
            on = e.timer.id == flash_timers(owner)[0]
            return MemoryKind.EVENT, f"the time that {owner} is {'on' if on else 'off'} in each flash is over"
        if e.timer:
            over = e.timer.type == TimerType.TON
            return MemoryKind.EVENT, (f"the delay before {owner} starts is over" if over else
                                      f"on until the time that {owner} runs on after its stop signal is over")
        return MemoryKind.RUN_STATE, (f"remembers that {owner} is meant to run"
                                      + ("" if e.retain else f", so that its delay goes on after the start signal"))
    name = e.target.removeprefix(f"{plan.id}_")
    step = next((s for s in plan.steps if e.target.startswith(s.id) and not e.target[len(s.id):len(s.id) + 1].isdigit()), None)
    if name.endswith("_USED"):
        return MemoryKind.SIGNAL, f"remembers that the signal ending step {step.number} was already used, until it clears"
    if name.endswith("_TIME"):
        return MemoryKind.EVENT, f"the delay of step {step.number} is over"
    if name.endswith("_COUNT"):
        return MemoryKind.EVENT, f"the count of step {step.number} is reached"
    if step:
        return MemoryKind.STEP, f"step {step.number}: {', '.join(step.active_outputs) or 'all outputs off'}"
    return {
        "START": (MemoryKind.EVENT, "a new start command has been accepted"),
        "START_SEEN": (MemoryKind.SIGNAL, "remembers that the start signal was already used, or was there during a stop, until it ends"
                       if e.held and e.blocks else "remembers that the sequence has started by itself after power-up, so it runs only once"
                       if e.held else "remembers that the start condition was already there, so it does not start again until it clears"),
        "ABORT": (MemoryKind.STATUS, "shows that the last run was stopped before its last step; no rung depends on it"),
        "RUN": (MemoryKind.RUN_STATE, f"remembers that the sequence of {', '.join(plan.outputs)} is running"),
        "REPEAT": (MemoryKind.EVENT, "the last step is over and the cycle begins again"),
    }[name]


def declarations(elements: list[MemoryElement]) -> str:
    """IEC 61131-3 variable declarations. They say what each state is after power-up, whatever the PLC does by default."""
    blocks = []
    for retain, qualifier in ((False, "NON_RETAIN"), (True, "RETAIN")):
        lines = []
        for m in [m for m in elements if m.retain == retain]:
            if m.kind in (MemoryKind.TIMER, MemoryKind.COUNTER):
                kind = m.set_when.rsplit("(", 1)[1].rstrip(")")
                lines.append(f"    {m.id} : {kind};  (* {m.address}: {m.purpose} *)")
            else:
                lines.append(f"    {m.id} : BOOL := FALSE;  (* {m.address}: {m.purpose} *)")
        if lines:
            blocks.append("\n".join([f"VAR {qualifier}", *lines, "END_VAR"]))
    return "\n".join(blocks)
