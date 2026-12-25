"""Boolean Logic Engine: turns the semantic IR and its sequence plans into typed equations.

One `Equation` says what decides one output or memory bit. It keeps what starts the bit apart
from what forces it off, so a stop can never end up inside just one of several parallel
branches. Equations know nothing about contacts or rungs; `logic_engine` draws them.
"""

from __future__ import annotations

from enum import Enum
from typing import Iterable, Optional

from pydantic import computed_field

from .expressions import (
    TRUE, CounterDone, Device, Edge, Expression, Memory, StepActive, TimerDone, _Node, all_of, any_of, literal, negate,
    signals, substitute, to_text,
)
from .ir import CounterType, TimerType
from .program_ir import (
    ActionType, DeviceRole, Operation, ProgramIR, Timer, condition_expression, trigger_expression,
)
from .sequence_engine import Implementation, SequencePlan, Step

OFF_ACTIONS = (ActionType.TURN_OFF, ActionType.RESET)


class Role(str, Enum):
    OUTPUT = "OUTPUT"
    MEMORY = "MEMORY"


class BlockKind(str, Enum):
    STOP = "STOP"
    RESET = "RESET"
    INHIBIT = "INHIBIT"    # must not run while this is true
    PERMIT = "PERMIT"      # may only run while something else is true
    SEQUENCE = "SEQUENCE"  # the order of the steps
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
    reset: Optional[Expression] = None  # while this is true the count is zero; None: nothing ever resets it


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
            return f"{self.target} = {self.counter.preset} counts of ({condition}){reset}"
        return f"{self.target} = {condition}"

    @property
    def stops(self) -> bool:
        return any(b.kind in (BlockKind.STOP, BlockKind.RESET) for b in self.blocks)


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
    """Devices whose IR is valid but which an equation of their own cannot reproduce faithfully.

    `managed` devices are driven by a sequence and do not have these limits.
    """
    reasons: dict[str, str] = {}
    for target in [t for t in output_targets(ir) if t not in managed]:
        on = ir.operations_on(target, ActionType.TURN_ON)
        off = ir.operations_on(target, *OFF_ACTIONS)
        blocks = off + ir.operations_on(target, ActionType.INHIBIT)
        state = ir.on_state(target)
        timed_on = [o for o in on if ir.timer_of(o)]
        timed_off = [o for o in blocks if ir.timer_of(o)]
        own_timers = {ir.timer_of(o).id for o in timed_on}
        runs_on = [t for o in timed_on if (t := ir.timer_of(o)).type != TimerType.TON]
        counters = [c for o in on if (c := ir.counter_of(o))]
        resets = [o for o in ir.operations
                  if o.action == ActionType.RESET and o.target in {*own_timers, *(c.id for c in counters)}]

        waits_on_itself = any(
            ir.condition(c).source == target for o in on + blocks for alt in ir.device_trigger(o) for c in alt)
        if waits_on_itself:
            reasons[target] = "it has to switch itself off after running, which needs a run-time timer."
        elif timed_on and (timed_off or len(on) > 1):
            reasons[target] = "it needs more than one start or stop delay, and a rung can hold only one timer."
        elif timed_off and (len(blocks) > 1 or (state and state.while_conditions)):
            reasons[target] = "a delayed stop cannot be combined with an immediate stop on the same rung."
        elif counters and (len(on) > 1 or blocks or (state and state.held)):
            reasons[target] = "a counter cannot yet be combined with other start or stop conditions."
        elif any(c.type == CounterType.CTD for c in counters):
            reasons[target] = ("a down counter (CTD) counts as finished from power-up until it is loaded, so the output "
                               "would be on at once. Leave out 'down' to count up to the same number.")
        elif runs_on and (blocks or resets or (state and state.while_conditions)):
            reasons[target] = (f"a {runs_on[0].type.value} timer keeps its output on after its input has ended, "
                               "so a stop could not switch it off at once.")
        if any(not o.trigger for o in resets):
            reasons[target] = f"the {'counter' if counters else 'timer'} reset does not say when it applies."
    return reasons


# ── Equations ──

def build_equations(ir: ProgramIR, withheld: Iterable[str] = (), sequences: Iterable[SequencePlan] = (),
                    retained: Iterable[str] = ()) -> list[Equation]:
    """Equations in the order in which the PLC must evaluate them. `retained` devices keep their state without power."""
    withheld = set(withheld)
    pending = [p for p in sequences if p.implementation == Implementation.STEP_BITS and not set(p.outputs) & withheld]
    managed = {d: p for p in pending for d in p.outputs}
    generator = _Generator(ir, set(retained), {t.timer for p in pending for s in p.steps for t in s.transitions if t.timer})
    for target in output_targets(ir):
        plan = managed.get(target)
        if plan in pending:
            pending.remove(plan)
            generator.add_sequence(plan)
        elif plan is None and target not in withheld:
            generator.add_device(target)
    generator.add_edge_memories()
    return generator.equations


class _Generator:
    def __init__(self, ir: ProgramIR, retained: set[str], timers_in_use: set[str]):
        self.ir = ir
        self.retained = retained
        self.timers_in_use = timers_in_use
        self.equations: list[Equation] = []
        self.run_bits = 0

    def _when(self, op: Operation) -> Expression:
        return trigger_expression(self.ir, self.ir.device_trigger(op))

    @staticmethod
    def _timer(timer: Timer, kind: TimerType | None = None) -> TimerBlock:
        return TimerBlock(id=timer.id, type=kind or timer.type, preset=timer.preset)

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
        blocks: list[Block] = []
        operations: list[str] = []
        timer: TimerBlock | None = None
        counter: CounterBlock | None = None
        if state and state.while_conditions:
            blocks.append(Block(kind=BlockKind.PERMIT, when=negate(trigger_expression(ir, state.while_conditions))))

        starts = ir.operations_on(target, ActionType.TURN_ON)
        for op in starts:
            operations.append(op.id)
            timer = self._timer(t) if (t := ir.timer_of(op)) else timer
            if c := ir.counter_of(op):
                resets = ir.operations_on(c.id, ActionType.RESET)
                operations += [o.id for o in resets]
                counter = CounterBlock(id=c.id, type=c.type, preset=c.preset,
                                       reset=any_of(map(self._when, resets)) if resets else None)
        start = any_of(self._when(op) for op in starts) if starts else None

        blocking = ir.operations_on(target, *OFF_ACTIONS, ActionType.INHIBIT)
        if timer:
            blocking += [o for o in ir.operations if o.action == ActionType.RESET and o.target == timer.id]
        for op in blocking:
            operations.append(op.id)
            if t := ir.timer_of(op):
                # "Stop N seconds after S" is an off-delay on the output.
                timer = self._timer(t, TimerType.TOF)
            if ir.device_trigger(op):
                blocks.append(Block(kind=_BLOCK_KINDS[op.action], when=self._when(op)))
        if blocking and not blocks and not starts and not held:
            return  # an unconditional stop on something nothing starts: the output is simply never driven

        def equation(name: str, role: Role, title: str, **parts) -> None:
            self.equations.append(Equation(target=name, role=role, title=title, operations=tuple(operations), **parts))

        network = {"start": start, "blocks": tuple(dict.fromkeys(blocks))}
        retain = target in self.retained
        if not timer and held and retain:
            # An output cannot be relied on to keep its state without power, so a bit of its own does.
            bit = f"{target}_RUN"
            equation(bit, Role.MEMORY, f"Stored state of {target}", held=True, retain=True, **network)
            equation(target, Role.OUTPUT, f"{target} follows its stored state", start=Memory(id=bit))
            return
        if not timer:
            equation(target, Role.OUTPUT, self._title(target, network, held, counter), held=held, counter=counter,
                     retain=retain and bool(counter), **network)
            return
        timer = self._own_timer(timer, target)
        title = f"Timer control for {target} ({timer.type.value}, {timer.preset}s)"
        stops = any(b.kind in (BlockKind.STOP, BlockKind.RESET) for b in blocks)
        if start not in (None, TRUE) and (held or stops or (_momentary(start) and timer.type == TimerType.TON)):
            # The trigger may be released before the timer finishes, so a run bit holds the enable.
            self.run_bits += 1
            bit = "RUN_SEQ" if self.run_bits == 1 else f"RUN_SEQ_{self.run_bits}"
            equation(bit, Role.MEMORY, f"Sequence activation for {target}", held=True, **network)
            network = {"start": Memory(id=bit)}
        equation(target, Role.OUTPUT, title, timer=timer, **network)

    @staticmethod
    def _title(target: str, network: dict, held: bool, counter: CounterBlock | None) -> str:
        if counter:
            return f"Counter control for {target} ({counter.type.value}, preset={counter.preset})"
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
                     operations: Iterable[str] = (), timer: Timer | None = None, role: Role = Role.MEMORY) -> None:
            self.equations.append(Equation(
                target=bit if isinstance(bit, str) else bit.id, role=role, title=f"{plan.id}: {title}",
                start=any_of(on), held=held, blocks=tuple(dict.fromkeys(blocks)), operations=tuple(operations),
                timer=self._timer(timer) if timer else None))

        def off_while(when: Expression) -> Block:
            return Block(kind=BlockKind.SEQUENCE, when=when)

        stops = [Block(kind=BlockKind.STOP, when=trigger_expression(ir, plan.stop))] if plan.stop else []
        resets = [Block(kind=BlockKind.RESET, when=trigger_expression(ir, plan.reset))] if plan.reset else []
        halts = stops + resets
        inhibits = {d: [Block(kind=BlockKind.INHIBIT, when=self._when(o))
                        for o in ir.operations_on(d, ActionType.INHIBIT) if o.trigger] for d in plan.outputs}

        # A new press counts only while nothing is running, so repeated or held Start cannot restart a step.
        trigger = trigger_expression(ir, plan.start)
        idle = any_of([negate(run)] + ([last] if last and plan.restart_when_completed else []))
        equation("accept a new start command", start, [all_of([trigger, negate(seen), idle])],
                 halts + [b for d in plan.steps[0].active_outputs for b in inhibits[d]])
        pressed = [all_of([condition_expression(c) for c in map(ir.condition, alternative) if "BUTTON" in c.source]
                          or [condition_expression(ir.condition(c)) for c in alternative])
                   for alternative in plan.start]
        equation("remember that start was given", seen, pressed or [start], held=not pressed)
        if stops:
            interrupted = all_of([run, *([negate(last)] if last else []), trigger_expression(ir, plan.stop)])
            equation("stopped before the last step", abort, [interrupted], [off_while(start), *resets], held=True)
        equation("sequence active", run, [start], halts, held=True, operations=plan.stop_operations)

        used = {s.id: Memory(id=f"{s.id}_USED") for s in plan.steps for t in s.transitions if t.needs_new_signal}

        def remember_signal(step: Step, left: Expression) -> None:
            """On from the scan in which the signal ends `step` until the signal clears."""
            signal = trigger_expression(ir, step.transitions[0].trigger)
            equation(f"step {step.number}: signal already used", used[step.id], [all_of([step_bit[step.id], left])],
                     [off_while(negate(run)), off_while(negate(signal))], held=True)

        entries: dict[str, list[Expression]] = {s.id: [] for s in plan.steps}
        entries[plan.steps[0].id].append(start)
        timed = []
        for step in plan.steps:
            for t in step.transitions:
                if t.timer:
                    timed.append((step, t))
                condition = TimerDone(id=t.timer) if t.timer else trigger_expression(ir, t.trigger)
                newly_on = [by_id[o].target for o in t.operations if by_id[o].action == ActionType.TURN_ON]
                entry = all_of([step_bit[step.id], condition, *([negate(used[step.id])] if step.id in used else []),
                                *(negate(b.when) for d in newly_on for b in inhibits[d])])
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
                     operations=[o.id for o in ir.operations if o.target == timer.id])
        for device in plan.outputs:
            steps = [step_bit[s.id] for s in plan.steps if device in s.active_outputs]
            equation(device, device, [run] if len(steps) == len(plan.steps) else steps, inhibits[device],
                     operations=[o.id for o in ir.operations_on(device)], role=Role.OUTPUT)

    # -- edges ---------------------------------------------------------

    def add_edge_memories(self) -> None:
        """Last in the program, so that every equation before them still sees the previous scan's state."""
        edges = dict.fromkeys(s for e in self.equations for s in signals(e.condition) if isinstance(s, Edge))
        for edge in edges:
            bit, state = edge_memory(edge)
            self.equations.append(Equation(target=bit.id, role=Role.MEMORY, start=state,
                                           title=f"Remember {edge.id} for the next scan"))


_BLOCK_KINDS = {ActionType.TURN_OFF: BlockKind.STOP, ActionType.RESET: BlockKind.RESET,
                ActionType.INHIBIT: BlockKind.INHIBIT}


def timer_instances(timer_id: str, device: str) -> tuple[str, str]:
    """The names a timer of the IR can have in the logic of the device: its own, or one shared with nobody."""
    return timer_id, f"{timer_id}_{device}"


# ── Power-up ──

FIRST_SCAN_DONE = "FIRST_SCAN_DONE"


def clear_in_first_scan(equations: list[Equation]) -> list[Equation]:
    """Switch every stored state off in the first scan, for a PLC that may keep its memory without power.

    IEC 61131-3 has no first-scan flag. FIRST_SCAN_DONE is an ordinary bit, set by the last rung, so it is off
    exactly once: during the first scan. It is the one bit that must not be retained.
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
        if e.counter and not e.retain:
            reset = any_of([negate(done), *([e.counter.reset] if e.counter.reset else [])])
            e = e.model_copy(update={"counter": e.counter.model_copy(update={"reset": reset})})
        elif (e.held or sees_old_state) and not e.retain:
            if not already_off:
                e = e.model_copy(update={"blocks": (*e.blocks, block)})
            cleared.add(e.target)
        result.append(e)
    return [*result, Equation(target=FIRST_SCAN_DONE, role=Role.MEMORY, start=TRUE,
                              title="The first scan after power-up is over")]


def _momentary(start: Expression) -> bool:
    return any(isinstance(s, Edge) or "BUTTON" in s.id for s in signals(start))


def _follows(plan: SequencePlan, step_id: str) -> str | None:
    ids = [s.id for s in plan.steps] + [None]
    return ids[ids.index(step_id) + 1]
