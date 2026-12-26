"""Boolean Logic Engine: turns the semantic IR and its sequence plans into typed equations.

One `Equation` says what decides one output or memory bit. It keeps what starts the bit apart
from what forces it off, so a stop can never end up inside just one of several parallel
branches. Equations know nothing about contacts or rungs; `logic_engine` draws them.
"""

from __future__ import annotations

from enum import Enum
from typing import Iterable, Mapping, Optional

from pydantic import computed_field

from .counting import plural
from .expressions import (
    TRUE, CounterDone, Device, Edge, Expression, Memory, StepActive, TimerDone, _Node, all_of, any_of, literal, negate,
    signals, substitute, to_text,
)
from .filling import guards, stop_signal
from .ir import CounterType, TimerType
from .program_ir import (
    ActionType, Counter, DeviceRole, Operation, OperationRole, ProgramIR, RestartInhibit, Timer, condition_expression,
    trigger_expression,
)
from .sequence_engine import Implementation, SequencePlan, Step, Transition

OFF_ACTIONS = (ActionType.TURN_OFF, ActionType.RESET)


class Role(str, Enum):
    OUTPUT = "OUTPUT"
    MEMORY = "MEMORY"


class BlockKind(str, Enum):
    STOP = "STOP"
    RESET = "RESET"
    INHIBIT = "INHIBIT"    # must not run while this is true
    PERMIT = "PERMIT"      # may only run while something else is true
    RESTART = "RESTART"    # it was stopped, and what started it has not ended since: see `RestartInhibit`
    SEQUENCE = "SEQUENCE"  # the order of the steps
    TIME = "TIME"          # the time that the target runs on after its stop is over
    POWER_UP = "POWER_UP"  # the first scan after power-up, see `clear_in_first_scan`


class Block(_Node):
    """While `when` is true the target is off, whatever started it."""
    kind: BlockKind
    when: Expression


class TimerBlock(_Node):
    id: str
    type: TimerType
    preset: float


class CounterBlock(_Node):
    id: str
    type: CounterType
    preset: int
    # While this is true the count is set back: a CTU to zero (R), a CTD to its preset (LD). None: nothing ever does.
    reset: Optional[Expression] = None


class Equation(_Node):
    target: str
    role: Role
    title: str
    start: Optional[Expression] = None  # None: no instruction starts it
    held: bool = False                  # stays on after `start` is gone
    retain: bool = False                # the stored state (or the count) has to survive a power failure
    blocks: tuple[Block, ...] = ()
    timer: Optional[TimerBlock] = None  # the target follows the timer; `condition` enables it
    counter: Optional[CounterBlock] = None
    lasting: bool = False               # the timer measures how long a condition lasts; it is no delay of the target
    operations: tuple[str, ...] = ()

    @property
    def itself(self) -> Expression:
        return Device(id=self.target) if self.role == Role.OUTPUT else Memory(id=self.target)

    @computed_field
    @property
    def condition(self) -> Expression:
        """(start OR itself) AND NOT every block."""
        on = [self.start] if self.start else []
        on += [self.itself] if self.held else []
        return all_of([any_of(on) if on else TRUE, *(negate(b.when) for b in self.blocks)])

    @computed_field
    @property
    def expression(self) -> Expression:
        if self.timer:
            return TimerDone(id=self.timer.id)
        return CounterDone(id=self.counter.id) if self.counter else self.condition

    @computed_field
    @property
    def text(self) -> str:
        condition = to_text(self.condition)
        if self.timer:
            return f"{self.target} = {self.timer.type.value} {self.timer.preset:g} s of ({condition})"
        if self.counter:
            reset = f", reset by {to_text(self.counter.reset)}" if self.counter.reset else ""
            down = "down from " if self.counter.type == CounterType.CTD else ""
            return f"{self.target} = {down}{self.counter.preset} counts of ({condition}){reset}"
        return f"{self.target} = {condition}"

    def as_drawn(self, bits: Mapping[str, str]) -> Equation:
        """The same logic in the names of the contacts: other rungs read a finished timer or counter from the bit that carries it."""
        carried = {block: Memory(id=bit) for block, bit in bits.items()}
        return self.model_copy(update={
            "start": self.start and substitute(self.start, carried),
            "blocks": tuple(b.model_copy(update={"when": substitute(b.when, carried)}) for b in self.blocks),
            "counter": self.counter and self.counter.model_copy(update={
                "reset": self.counter.reset and substitute(self.counter.reset, carried)})})

    @property
    def stops(self) -> bool:
        return any(b.kind in (BlockKind.STOP, BlockKind.RESET, BlockKind.TIME) for b in self.blocks)


# ── Edges ──

def edge_memory(edge: Edge) -> tuple[Memory, Expression]:
    """The bit that remembers the state before the edge, and what it is set from at the end of each scan.

    It is off after power-up, so a signal that is already on (or off) then is not taken for a change.
    """
    rising = edge.direction == "RISING"
    return Memory(id=f"{edge.id}_WAS_{'OFF' if rising else 'ON'}"), literal(Device(id=edge.id), not rising)


def expand_edges(e: Expression) -> Expression:
    """Replace every edge by the device's state now and its remembered state one scan ago."""
    found = {s.key: s for s in signals(e) if isinstance(s, Edge)}
    return substitute(e, {k: all_of([literal(Device(id=s.id), s.direction == "RISING"), edge_memory(s)[0]])
                          for k, s in found.items()}) if found else e


# ── Which devices can be expressed ──

def output_targets(ir: ProgramIR) -> list[str]:
    outputs = {d.id for d in ir.devices if d.role == DeviceRole.OUTPUT}
    operated = [o.target for o in ir.operations if o.target in outputs]
    return list(dict.fromkeys(operated + [s.subject for s in ir.states if s.held]))


def unsupported_devices(ir: ProgramIR, managed: set[str] | frozenset[str] = frozenset()) -> dict[str, str]:
    """Devices whose IR is valid but which equations of their own cannot reproduce faithfully.

    `managed` devices are driven by a sequence and do not have these limits.
    """
    reasons: dict[str, str] = {}
    for target in [t for t in output_targets(ir) if t not in managed]:
        on = ir.operations_on(target, ActionType.TURN_ON)
        blocks = ir.operations_on(target, *OFF_ACTIONS, ActionType.INHIBIT)
        state = ir.on_state(target)
        timed_on = [o for o in on if ir.timer_of(o)]
        timed_off = [o for o in blocks if ir.timer_of(o)]
        started_by, stopped_by = ({ir.timer_of(o).id for o in timed} for timed in (timed_on, timed_off))
        runs_on = [t for o in timed_on if (t := ir.timer_of(o)).type != TimerType.TON]
        counters = [c for o in on + blocks for c in ir.counters_of(o)]
        resets = [o for o in ir.operations if o.action == ActionType.RESET]

        waits_on_itself = any(
            ir.condition(c).source == target for o in on + blocks for alt in ir.device_trigger(o) for c in alt)
        if waits_on_itself:
            reasons[target] = "it has to switch itself off after running, which needs a run-time timer."
        elif timed_on and len(on) > 1:
            reasons[target] = "it has several start conditions, and one of them with a delay. Give each start its own output."
        elif len(timed_off) > 1:
            reasons[target] = "it has more than one delayed stop, so it is not clear which delay counts."
        elif any(o.target in stopped_by for o in resets):
            reasons[target] = ("it is not clear what resetting the delay before a stop should do: stop at once, or begin the delay "
                               "again.")
        elif runs_on and (blocks or any(o.target in started_by for o in resets) or (state and state.while_conditions)):
            reasons[target] = (f"a {runs_on[0].type.value} timer keeps its output on after its input has ended, "
                               "so a stop could not switch it off at once.")
        elif any(c.from_step for c in counters):
            another = next(c for c in counters if c.from_step)
            reasons[target] = (f"'another {another.preset} {plural(another.noun or 'product')}' counts from an earlier step, but the "
                               "instructions form no sequence of steps.")
        elif any(ir.gate_of(o) for o in on + blocks):
            reasons[target] = "it waits for a signal after its delay, which needs the steps of a sequence, and the instructions form none."
        if any(not o.trigger for o in resets if o.target in {*started_by, *(c.id for c in counters)}):
            reasons[target] = f"the {'counter' if counters else 'timer'} reset does not say when it applies."
    return reasons


# ── Equations ──

def build_equations(ir: ProgramIR, withheld: Iterable[str] = (), sequences: Iterable[SequencePlan] = (),
                    retained: Iterable[str] = ()) -> list[Equation]:
    """Equations in the order in which the PLC must evaluate them. `retained` devices keep their state without power."""
    withheld = set(withheld)
    pending = [p for p in sequences if p.implementation == Implementation.STEP_BITS and not set(p.outputs) & withheld]
    managed = {d: p for p in pending for d in p.outputs}
    generator = _Generator(ir, set(retained), withheld, {x for p in pending for s in p.steps for x in [*s.timers, *s.counters]})
    for target in output_targets(ir):
        plan = managed.get(target)
        if plan in pending:
            pending.remove(plan)
            generator.add_sequence(plan)
        elif plan is None and target not in withheld:
            generator.add_device(target)
    # A count that was asked for is kept even if nothing waits for it. What waits for it may be withheld, though.
    generator.add_counters([c for c in ir.counters if not any(c in ir.counters_of(o) for o in ir.operations)])
    generator.add_edge_memories()
    if any(s.id == FIRST_SCAN_DONE for e in generator.equations if e.counter and e.counter.reset for s in signals(e.counter.reset)):
        generator.equations.append(_first_scan_over())
    return generator.equations


class _Generator:
    def __init__(self, ir: ProgramIR, retained: set[str], withheld: set[str], in_steps: set[str]):
        self.ir = ir
        self.retained = retained
        self.withheld = withheld
        self.timers_in_use = set(in_steps)
        self.counters_in_use = set(in_steps)  # those with an equation; the ones of steps get theirs with the step
        self.equations: list[Equation] = []
        self.run_bits = 0

    def _when(self, op: Operation) -> Expression:
        return trigger_expression(self.ir, self.ir.signal_trigger(op))

    @staticmethod
    def _timer(timer: Timer, kind: TimerType | None = None) -> TimerBlock:
        return TimerBlock(id=timer.id, type=kind or timer.type, preset=timer.preset)

    # -- counters ------------------------------------------------------

    def _counter(self, counter: Counter, begins_again: Iterable[Expression] = (), outside_step: Expression | None = None,
                 halts: Iterable[Expression] = ()) -> CounterBlock:
        """A step's counter is set back whenever its step is not active, so it also begins right after power-up. What stops the whole sequence
        (`halts`) ends the step as well."""
        resets = [self._when(o) for o in self.ir.operations
                  if o.action == ActionType.RESET and o.target == counter.id and o.trigger]
        resets = [*begins_again, *resets]
        if outside_step is not None:
            resets = [outside_step, *(r for r in resets if r not in halts)]
        elif counter.type == CounterType.CTD:
            # A CTD is at zero, and so "done", until it is loaded for the first time.
            resets.insert(0, negate(Memory(id=FIRST_SCAN_DONE)))
        return CounterBlock(id=counter.id, type=counter.type, preset=counter.preset, reset=any_of(resets) if resets else None)

    def _reset_operations(self, block: Counter | Timer) -> list[str]:
        return [o.id for o in self.ir.operations if o.target == block.id]

    def add_awaited(self, triggers: Iterable[Trigger]) -> None:
        """The bits of the counts and of the lasting conditions that the triggers wait for."""
        for trigger in triggers:
            self.add_counters(self.ir.counters_in(trigger))
            for t in self.ir.lasting_in(trigger):
                if t.id not in self.timers_in_use:
                    self.equations.append(self._lasting(t, done_bit(t.id), Role.MEMORY))

    def _lasting(self, timer: Timer, target: str, role: Role) -> Equation:
        """Its input is the condition itself, never a stored one: as soon as the condition breaks off, the time begins again."""
        self.timers_in_use.add(timer.id)
        resets = tuple(Block(kind=BlockKind.RESET, when=self._when(o)) for o in self.ir.operations
                       if o.action == ActionType.RESET and o.target == timer.id and o.trigger)
        states = trigger_expression(self.ir, timer.enabled_by)
        return Equation(target=target, role=role, lasting=True, timer=self._timer(timer), start=states, blocks=resets,
                        title=f"{to_text(states)} for {timer.preset:g} s without a break", operations=tuple(self._reset_operations(timer)))

    def add_counters(self, counters: Iterable[Counter]) -> None:
        """One bit per counter, on while the count is reached. Whatever waits for the count reads this bit."""
        for c in counters:
            if c.id not in self.counters_in_use | self.withheld:
                self.counters_in_use.add(c.id)
                self.equations.append(Equation(
                    target=done_bit(c.id), role=Role.MEMORY, title=_counter_title(c), counter=self._counter(c),
                    start=trigger_expression(self.ir, c.counts), operations=tuple(self._reset_operations(c)),
                    retain=c.id in self.retained))

    def _drives_alone(self, target: str) -> Counter | Timer | None:
        """The counter or the timer of a lasting condition whose output can switch the device directly: nothing else decides about
        either of them."""
        ir = self.ir
        starts, state = ir.operations_on(target, ActionType.TURN_ON), ir.on_state(target)
        others = ir.operations_on(target, *OFF_ACTIONS, ActionType.INHIBIT)
        if len(starts) != 1 or others or ir.timer_of(starts[0]) or state and (state.held or state.while_conditions):
            return None
        blocks = ir.blocks_of(starts[0])
        alone = len(blocks) == 1 and trigger_expression(ir, starts[0].trigger) in (CounterDone(id=blocks[0].id), TimerDone(id=blocks[0].id))
        return blocks[0] if alone and sum(blocks[0] in ir.blocks_of(o) for o in ir.operations) == 1 else None

    # -- devices with logic of their own -------------------------------

    def _own_timer(self, timer: TimerBlock, target: str) -> TimerBlock:
        """Two devices with the same delay still need a timer each, because each can be stopped on its own."""
        if timer.id in self.timers_in_use:
            timer = timer.model_copy(update={"id": timer_instances(timer.id, target)[1]})
        self.timers_in_use.add(timer.id)
        return timer

    def add_device(self, target: str) -> None:
        ir = self.ir
        state = ir.on_state(target)
        held = bool(state and state.held)
        starts = ir.operations_on(target, ActionType.TURN_ON)
        if isinstance(alone := self._drives_alone(target), Timer):
            equation = self._lasting(alone, target, Role.OUTPUT)
            self.equations.append(equation.model_copy(update={"operations": (starts[0].id, *equation.operations)}))
            return
        if counter := alone:
            self.counters_in_use.add(counter.id)
            self.equations.append(Equation(
                target=target, role=Role.OUTPUT, title=f"Counter control for {target} ({counter.type.value}, preset={counter.preset})",
                start=trigger_expression(ir, counter.counts), counter=self._counter(counter), retain=counter.id in self.retained,
                operations=(starts[0].id, *self._reset_operations(counter))))
            return

        delays = [t for o in starts if (t := ir.timer_of(o))]
        blocking = ir.operations_on(target, *OFF_ACTIONS, ActionType.INHIBIT)
        blocking += [o for o in ir.operations if o.action == ActionType.RESET and o.target in {t.id for t in delays}]
        permits = state.while_conditions if state else []
        self.add_awaited([*map(ir.signal_trigger, starts + blocking), permits])
        operations = [o.id for o in starts + blocking]
        start = any_of(map(self._when, starts)) if starts else None

        blocks = [Block(kind=BlockKind.PERMIT, when=negate(trigger_expression(ir, permits)))] if permits else []
        delayed: list[Block] = []  # "stop N seconds after S" is an off-delay on the output
        needed: list[Block] = []   # "after 5 seconds, start A only if S": S holds A off, but not the time
        run_on = next((t for o in blocking if (t := ir.timer_of(o))), None)
        for op in blocking:
            if ir.signal_trigger(op):
                kind = delayed if ir.timer_of(op) else needed if waits_behind_the_delay(op, delays, run_on) else blocks
                kind.append(Block(kind=_BLOCK_KINDS[op.action], when=stop_signal(ir, op)))
        if blocking and not blocks and not delayed and not starts and not held:
            return  # an unconditional stop on something nothing starts: the output is simply never driven

        def equation(name: str, role: Role, title: str, **parts) -> None:
            self.equations.append(Equation(target=name, role=role, title=title, operations=tuple(operations), **parts))

        inhibit = ir.restart_inhibit(target) if start else None
        if inhibit:
            self.equations.append(self._restart_lock(inhibit, retain=target in self.retained))
        locked = [Block(kind=BlockKind.RESTART, when=Memory(id=lock_bit(target)))] if inhibit else []

        natural = bool(start and run_on) and not delays and not blocks and all(b.when == negate(start) for b in delayed)
        if natural:
            delayed = []  # "run it while S, and 5 seconds longer": the timer alone does both
            held = False
        network = {"start": start, "blocks": tuple(dict.fromkeys(blocks + delayed + locked))}
        retain = target in self.retained
        if not delays and not run_on and held and retain:
            # An output cannot be relied on to keep its state without power, so a bit of its own does.
            bit = f"{target}_RUN"
            equation(bit, Role.MEMORY, f"Stored state of {target}", held=True, retain=True, **network)
            equation(target, Role.OUTPUT, f"{target} follows its stored state", start=Memory(id=bit))
            return
        if not delays and not run_on:
            equation(target, Role.OUTPUT, self._title(target, network, held), held=held, **network)
            return

        delay = self._own_timer(self._timer(delays[0]), target) if delays else None
        run_on = self._own_timer(self._timer(run_on, TimerType.TOF), target) if run_on else None
        # What starts it may be over before the time is, or before the instruction that ends it. A stop command is no reason to store what a
        # signal starts: without that signal the output would not have gone on either. Only a step of a process goes on until the stop.
        roles, ends = {o.role for o in starts}, {o.role for o in blocking if o.action in OFF_ACTIONS}
        goes_on = roles != {OperationRole.LEVEL} and (OperationRole.STOP in ends or OperationRole.STEP in roles and bool(ends))
        stored = start not in (None, TRUE) and (
            held or not natural and (goes_on or momentary(start) and (bool(delayed) or (delay or run_on).type == TimerType.TON)))
        if delayed and not stored and start not in (None, TRUE):
            # "Stop it 3 seconds after Stop is pressed": that time belongs to the stop. When its signal ends, the output ends at once.
            blocks = [*blocks, Block(kind=BlockKind.PERMIT, when=negate(start))]
        separate = bool(run_on) and bool(delay or blocks)  # an output can only follow one block directly
        if stored or separate:
            self.run_bits += 1
            bit = "RUN_SEQ" if self.run_bits == 1 else f"RUN_SEQ_{self.run_bits}"
            equation(bit, Role.MEMORY, f"Sequence activation for {target}", held=stored, **network)
            network = {"start": Memory(id=bit)}
        if separate and delay:
            equation(done_bit(delay.id), Role.MEMORY, f"Delay before {target} starts ({delay.type.value}, {delay.preset}s)",
                     timer=delay, **network)
            network = {"start": TimerDone(id=delay.id)}
        if separate and blocks:
            # The time goes on after an immediate stop, so the output may only stay on as long as it was not interrupted.
            equation(done_bit(run_on.id), Role.MEMORY, f"{target} may run on ({run_on.type.value}, {run_on.preset}s)",
                     timer=run_on, **network)
            over = Block(kind=BlockKind.TIME, when=negate(TimerDone(id=run_on.id)))
            equation(target, Role.OUTPUT, f"{target} runs on after its stop signal, until its time is over or it is stopped at once",
                     held=True, blocks=(*dict.fromkeys(blocks), over), **network)
            return
        timer = run_on or delay
        if needed:
            equation(done_bit(timer.id), Role.MEMORY, f"Delay before {target} starts ({timer.type.value}, {timer.preset}s)", timer=timer,
                     **network)
            equation(target, Role.OUTPUT, f"{target} runs after its delay while it is allowed to", start=TimerDone(id=timer.id),
                     blocks=tuple(dict.fromkeys(needed)))
            return
        equation(target, Role.OUTPUT, f"Timer control for {target} ({timer.type.value}, {timer.preset}s)", timer=timer, **network)

    def _restart_lock(self, inhibit: RestartInhibit, retain: bool) -> Equation:
        """On from a stop until the signal that started the output has ended, or a button starts it anew. It stores that the output was
        stopped, never that it runs: the output still ends with its signal."""
        signal = trigger_expression(self.ir, inhibit.signal)
        stop = any_of(self._when(o) for o in self.ir.operations if o.id in inhibit.stopped_by)
        ends = [Block(kind=BlockKind.PERMIT, when=negate(signal))]
        ends += [Block(kind=BlockKind.RESET, when=trigger_expression(self.ir, inhibit.released_by))] if inhibit.released_by else []
        return Equation(target=lock_bit(inhibit.device), role=Role.MEMORY, start=stop, held=True, retain=retain, blocks=tuple(ends),
                        operations=tuple(inhibit.stopped_by),
                        title=f"After a stop, {inhibit.device} waits until {to_text(signal)} has ended and comes again")

    @staticmethod
    def _title(target: str, network: dict, held: bool) -> str:
        stops = any(b.kind in (BlockKind.STOP, BlockKind.RESET) for b in network["blocks"])
        title = "Start" if not stops else "Stop control for" if network["start"] is None else "Start/Stop control for"
        return f"{title} {target}" + (" with seal-in" if held else "")

    # -- sequences -----------------------------------------------------

    def add_sequence(self, plan: SequencePlan) -> None:
        """One memory bit per step.

        Steps are evaluated last to first: a step switches on in the same scan in which the
        previous one switches off, and the sequence can advance by at most one step per scan.
        """
        ir = self.ir
        start, seen, abort, run, again = (Memory(id=plan.bit(n)) for n in (
            "START", "START_SEEN", "ABORT", "RUN", "REPEAT"))
        step_bit = {s.id: StepActive(id=s.id) for s in plan.steps}
        repeats = any(t.to != _follows(plan, s.id) for s in plan.steps for t in s.transitions)
        by_id = {o.id: o for o in ir.operations}
        last = step_bit[plan.steps[-1].id] if not plan.steps[-1].transitions else None

        def equation(title: str, bit, on: Iterable[Expression], blocks: Iterable[Block] = (), held: bool = False,
                     operations: Iterable[str] = (), timer: Timer | None = None, role: Role = Role.MEMORY,
                     counter: CounterBlock | None = None) -> None:
            self.equations.append(Equation(
                target=bit if isinstance(bit, str) else bit.id, role=role, title=f"{plan.id}: {title}",
                start=any_of(on), held=held, blocks=tuple(dict.fromkeys(blocks)), operations=tuple(operations),
                timer=self._timer(timer) if timer else None, counter=counter))

        own = [ir.signal_trigger(o) for d in plan.outputs for o in ir.requirements_on(d)]
        self.add_awaited([plan.start, plan.stop, plan.reset, *own, *(t.trigger for s in plan.steps for t in s.transitions)])

        def off_while(when: Expression) -> Block:
            return Block(kind=BlockKind.SEQUENCE, when=when)

        stops = [Block(kind=BlockKind.STOP, when=trigger_expression(ir, plan.stop))] if plan.stop else []
        resets = [Block(kind=BlockKind.RESET, when=trigger_expression(ir, plan.reset))] if plan.reset else []
        halts = stops + resets
        lasting = trigger_expression(ir, plan.runs_while) if plan.runs_while else TRUE
        ended = [Block(kind=BlockKind.PERMIT, when=negate(lasting))] if plan.runs_while else []
        inhibits = {d: [Block(kind=BlockKind.INHIBIT, when=self._when(o)) for o in ir.requirements_on(d)] for d in plan.outputs}

        # A new press counts only while nothing is running, so repeated or held Start cannot restart a step.
        trigger = trigger_expression(ir, plan.start)
        idle = any_of([negate(run)] + ([last] if last and plan.restart_when_completed else []))
        equation("accept a new start command", start, [all_of([trigger, negate(seen), idle])],
                 halts + [b for d in plan.steps[0].active_outputs for b in inhibits[d]])
        pressed = [all_of([condition_expression(c) for c in map(ir.condition, alternative) if "BUTTON" in c.source]
                          or [condition_expression(ir.condition(c)) for c in alternative])
                   for alternative in plan.start]
        if plan.runs_while == plan.start and plan.start:
            # The signal that runs the sequence is used up when it has begun, and also if it was there during a stop. It has to come again.
            equation("remember that the start signal was used", seen, [start, *(all_of([trigger, b.when]) for b in halts)], ended, held=True)
        else:
            equation("remember that start was given", seen, pressed or [start], held=not pressed)
        if stops:
            interrupted = all_of([run, *([negate(last)] if last else []), trigger_expression(ir, plan.stop)])
            equation("stopped before the last step", abort, [interrupted], [off_while(start), *resets], held=True)
        equation("sequence active", run, [start], halts + ended, held=True, operations=plan.stop_operations)

        used = {s.id: Memory(id=f"{s.id}_USED") for s in plan.steps for t in s.transitions if t.needs_new_signal}

        def remember_signal(step: Step, left: Expression) -> None:
            """On from the scan in which the signal ends `step` until the signal clears."""
            signal = trigger_expression(ir, step.transitions[0].trigger)
            equation(f"step {step.number}: signal already used", used[step.id], [all_of([step_bit[step.id], left])],
                     [off_while(negate(run)), off_while(negate(signal))], held=True)

        guarded = guards(ir, plan)

        def ends_already(step: Step, device: str) -> list[Expression]:
            """What ends the step together with `device`, and can be there before the step begins. What fills also stays off while the signal
            of the last cycle is still there."""
            guard = guarded.get((step.id, device))
            full = [guard.holds(device, used.get(step.id))] if guard else []
            standing = [(t, [a for a in t.standing if not guard or a not in guard.trigger]) for t in step.transitions
                        if device not in plan.step(t.to).active_outputs]
            return full + [all_of([trigger_expression(ir, rest), *([negate(used[step.id])] if step.id in used else [])]) for _, rest in standing if rest]

        def waits_until_allowed(t: Transition) -> list[Block]:
            """What later steps wait for has to be allowed to run before its step begins. That must not hold back anything else:
            another device of the step, or a later step that does not follow on from it."""
            waiting = {by_id[o].target for o in t.operations}
            for u in [u for s in plan.steps[plan.steps.index(plan.step(t.to)):] for u in s.transitions]:
                named = {ir.condition(c).source for a in u.trigger for c in a} & set(plan.outputs)
                if named and not named & waiting:
                    return []
                waiting |= {by_id[o].target for o in u.operations}
            shared = [set(inhibits[by_id[o].target]) if by_id[o].action == ActionType.TURN_ON else set() for o in t.operations]
            return [b for o in t.operations[:1] for b in inhibits[by_id[o].target] if all(b in blocks for blocks in shared)]

        entries: dict[str, list[Expression]] = {s.id: [] for s in plan.steps}
        entries[plan.steps[0].id].append(start)
        timed = []
        for step in plan.steps:
            for t in step.transitions:
                if t.timer:
                    timed.append((step, t))
                condition = TimerDone(id=t.timer) if t.timer else trigger_expression(ir, t.trigger)
                entry = all_of([step_bit[step.id], condition, *([negate(used[step.id])] if step.id in used else []),
                                *(negate(b.when) for b in waits_until_allowed(t))])
                if _follows(plan, step.id) == t.to:
                    entries[t.to].append(entry)
                else:
                    equation(f"step {step.number} complete, repeat from step {plan.step(t.to).number}", again, [entry],
                             operations=t.operations)
                    entries[t.to].append(again)
                    if step.id in used:
                        remember_signal(step, again)

        for step in reversed(plan.steps):
            following = _follows(plan, step.id)
            if following and step.id in used:
                # Between these two equations both step bits are on for exactly the scan of the change.
                remember_signal(step, step_bit[following])
            leave = [step_bit[following]] if following else [again] if repeats else (
                [start] if plan.restart_when_completed else [])
            equation(f"step {step.number}: {', '.join(step.active_outputs) or 'all outputs off'}", step_bit[step.id],
                     entries[step.id], [off_while(negate(run)), *map(off_while, leave)], held=True,
                     operations=step.operations)
        for step, t in timed:
            timer = ir.timer(t.timer)
            own_resets = [Block(kind=BlockKind.RESET, when=self._when(o)) for o in ir.operations
                          if o.action == ActionType.RESET and o.target == timer.id and o.trigger]
            running = any_of(step_bit[s] for s in t.timed_from)
            equation(f"step {step.number}: {timer.preset:g} s", f"{step.id}_TIME",
                     [all_of([running, trigger_expression(ir, t.trigger)])],
                     [b for b in own_resets if b.when not in [h.when for h in halts]], timer=timer,
                     operations=[*t.operations, *(o.id for o in ir.operations if o.target == timer.id)])
        for step in plan.steps:
            for c in map(ir.counter, step.counters):
                kept = plan.kept(c.id)
                block = self._counter(c, [step_bit.get(b) or Memory(id=b) for b in kept.begins_again]) if kept else self._counter(
                    c, outside_step=negate(step_bit[step.id]), halts=[h.when for h in halts])
                equation(f"step {step.number}: {_counter_title(c)}", f"{step.id}_COUNT", [trigger_expression(ir, c.counts)], counter=block,
                         operations=self._reset_operations(c))
        for device in plan.outputs:
            # The step bit follows one scan later, so a stop signal that is already there has to act on the output itself.
            steps = [all_of([step_bit[s.id], *map(negate, ends_already(s, device))]) for s in plan.steps if device in s.active_outputs]
            equation(device, device, [run] if steps == list(step_bit.values()) else steps, inhibits[device],
                     operations=[o.id for o in ir.operations_on(device)], role=Role.OUTPUT)

    # -- edges ---------------------------------------------------------

    def add_edge_memories(self) -> None:
        """Last in the program, so that every equation before them still sees the previous scan's state."""
        read = [x for e in self.equations for x in (e.condition, e.counter and e.counter.reset) if x]
        edges = dict.fromkeys(s for x in read for s in signals(x) if isinstance(s, Edge))
        for edge in edges:
            bit, state = edge_memory(edge)
            self.equations.append(Equation(target=bit.id, role=Role.MEMORY, start=state,
                                           title=f"Remember {edge.id} for the next scan"))


_BLOCK_KINDS = {ActionType.TURN_OFF: BlockKind.STOP, ActionType.RESET: BlockKind.RESET,
                ActionType.INHIBIT: BlockKind.INHIBIT}


def waits_behind_the_delay(op: Operation, delays: list[Timer], run_on: Timer | None) -> bool:
    """Whether a requirement acts on the output after its delay. What is only needed for running must not hold back the time."""
    return op.role == OperationRole.REQUIREMENT and bool(delays) and not run_on


def done_bit(block_id: str) -> str:
    """The bit that carries the output Q of a timer or counter to other rungs."""
    return f"{block_id}_Q"


def lock_bit(device: str) -> str:
    """The bit that keeps the device off after a stop, until its start signal has ended."""
    return f"{device}_LOCK"


# ── Flashing lights ──

def flash_bit(light: str) -> str:
    """The bit that is on as long as the light is to flash."""
    return f"{light}_FLASH"


def flash_timers(light: str) -> tuple[str, str]:
    return f"{light}_ON", f"{light}_OFF"


def add_flashing(ir: ProgramIR, equations: list[Equation]) -> list[Equation]:
    """What switched the light on now switches its flash bit, and two timers switch the light by turns while that is on.

    Whoever waits for the light waits for the flashing, and not for a single flash.
    """
    result: list[Equation] = []
    flashing = {f.device: f for f in ir.flashes if any(e.target == f.device and e.role == Role.OUTPUT for e in equations)}
    bits: dict[Expression, Expression] = {Device(id=d): Memory(id=flash_bit(d)) for d in flashing}
    for e in equations:
        e = _reads(e, bits) if bits else e
        flash = flashing.get(e.target)
        if not flash:
            result.append(e)
            continue
        light, bit = e.target, Memory(id=flash_bit(e.target))
        on, off = flash_timers(light)
        words = light.replace("_", " ").title()
        result += [
            e.model_copy(update={"target": bit.id, "role": Role.MEMORY, "title": f"{words}: flashes while this is on"}),
            Equation(target=f"{on}_TIME", role=Role.MEMORY, title=f"{words}: on time of each flash", operations=e.operations,
                     start=all_of([bit, negate(TimerDone(id=off))]), timer=TimerBlock(id=on, type=TimerType.TON, preset=flash.on.preset)),
            Equation(target=f"{off}_TIME", role=Role.MEMORY, title=f"{words}: off time between two flashes", operations=e.operations,
                     start=TimerDone(id=on), timer=TimerBlock(id=off, type=TimerType.TON, preset=flash.off.preset)),
            Equation(target=light, role=Role.OUTPUT, title=f"{words}: flashing", operations=e.operations, start=bit,
                     blocks=(Block(kind=BlockKind.TIME, when=TimerDone(id=on)),)),
        ]
    return result


def _reads(e: Equation, bits: dict[Expression, Expression]) -> Equation:
    names = {d.key: bit for d, bit in bits.items()}
    return e.model_copy(update={
        "start": e.start and substitute(e.start, names),
        "blocks": tuple(b.model_copy(update={"when": substitute(b.when, names)}) for b in e.blocks),
        "counter": e.counter and e.counter.model_copy(update={"reset": e.counter.reset and substitute(e.counter.reset, names)})})


def _counter_title(c: Counter) -> str:
    things = f" ({c.noun})" if c.noun else ""
    return f"count down from {c.preset}{things}" if c.type == CounterType.CTD else f"count to {c.preset}{things}"


def timer_instances(timer_id: str, device: str) -> tuple[str, str]:
    """The names a timer of the IR can have in the logic of the device: its own, or one shared with nobody."""
    return timer_id, f"{timer_id}_{device}"


# ── Power-up ──

FIRST_SCAN_DONE = "FIRST_SCAN_DONE"


def _first_scan_over() -> Equation:
    """IEC 61131-3 has no first-scan flag. An ordinary bit, set by the last rung, is off exactly once: during the first scan."""
    return Equation(target=FIRST_SCAN_DONE, role=Role.MEMORY, start=TRUE, title="The first scan after power-up is over")


def clear_in_first_scan(equations: list[Equation]) -> list[Equation]:
    """Switch every stored state off in the first scan, for a PLC that may keep its memory without power.

    FIRST_SCAN_DONE is the one bit that must not be retained.
    """
    done = Memory(id=FIRST_SCAN_DONE)
    block = Block(kind=BlockKind.POWER_UP, when=negate(done))
    position = {e.target: i for i, e in enumerate(equations)}
    cleared: set[str] = set()  # off during the first scan, whatever was stored
    result = []
    for i, e in enumerate(equations):
        condition = expand_edges(e.condition)
        sees_old_state = e.role == Role.OUTPUT and any(
            position.get(s.id, -1) >= i and not equations[position[s.id]].retain for s in signals(condition))
        already_off = any(b.when == negate(Memory(id=bit)) for b in e.blocks for bit in cleared)
        if e.target == FIRST_SCAN_DONE:
            continue
        if e.counter and not e.retain:
            known = e.counter.reset
            reset = known if known and any(s.id == FIRST_SCAN_DONE for s in signals(known)) else any_of(
                [negate(done), *([known] if known else [])])
            e = e.model_copy(update={"counter": e.counter.model_copy(update={"reset": reset})})
        elif (e.held or sees_old_state) and not e.retain:
            if not already_off:
                e = e.model_copy(update={"blocks": (*e.blocks, block)})
            cleared.add(e.target)
        result.append(e)
    return [*result, _first_scan_over()]


def momentary(start: Expression) -> bool:
    """Whether the signal is over before a delay is: a button is released, and a change lasts one scan."""
    return any(isinstance(s, Edge) or "BUTTON" in s.id for s in signals(start))


def _follows(plan: SequencePlan, step_id: str) -> str | None:
    ids = [s.id for s in plan.steps] + [None]
    return ids[ids.index(step_id) + 1]
