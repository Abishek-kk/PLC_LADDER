"""Ladder rung generator: draws validated Boolean equations as contacts, branches and coils.

It decides nothing about the logic. AND becomes contacts in series and OR becomes parallel
branches, grouped exactly as in the equation; `ladder_validator` checks the result.
"""

from __future__ import annotations

from typing import Iterable

from .boolean_engine import Equation, Role, build_equations, expand_edges
from .boolean_validator import done_bits
from .expressions import (
    SIGNALS, And, Constant, CounterDone, Equal, Expression, Not, NotEqual, Signal, TimerDone, to_text,
)
from .ir import (
    Coil, CoilType, ComponentType, Contact, ContactType, CounterConfig, Instruction, LatchStyle, LogicBlock, LogicType,
    Network, Parallel, Rung, Series, TimerConfig, contacts,
)
from .memory_engine import allocate
from .program_ir import DeviceRole, ProgramIR
from .sequence_engine import SequencePlan

_TYPES = {"I": ComponentType.DIGITAL_INPUT, "Q": ComponentType.DIGITAL_OUTPUT, "M": ComponentType.MEMORY}


def assign_addresses(ir: ProgramIR) -> dict[str, str]:
    """One address per physical device, so every contact and coil for it agrees."""
    addresses: dict[str, str] = {}
    counts = {"I": 0, "Q": 0}
    for d in ir.devices:
        prefix = "Q" if d.role == DeviceRole.OUTPUT else "I"
        addresses[d.id] = f"{prefix}{counts[prefix]}"
        counts[prefix] += 1
    return addresses


def build_rungs(ir: ProgramIR, withheld: set[str] | frozenset[str] = frozenset(),
                sequences: list[SequencePlan] | tuple[SequencePlan, ...] = ()) -> list[Rung]:
    """Generate the equations of a validated IR and draw them."""
    return draw_rungs(ir, build_equations(ir, withheld, sequences))


def draw_rungs(ir: ProgramIR, equations: Iterable[Equation], latching: LatchStyle = LatchStyle.SEAL_IN) -> list[Rung]:
    return _Drawer(ir, list(equations), latching).rungs


class _Drawer:
    def __init__(self, ir: ProgramIR, equations: list[Equation], latching: LatchStyle):
        self.ir = ir
        self.latching = latching
        self.done_bits = done_bits(equations)
        self.rungs: list[Rung] = []
        self.counts = {"T": 0, "C": 0}
        memory = [e for e in equations if e.role == Role.MEMORY]
        self.addresses = assign_addresses(ir) | allocate(equations)
        self.descriptions = {e.target: f"{block.id} done" if (block := e.timer or e.counter) else e.title for e in memory}
        for e in equations:
            self._draw(e)

    # -- contacts ------------------------------------------------------

    def _network(self, e: Expression, value: bool = True) -> Network:
        """Contacts that conduct exactly while `e` has the given value."""
        if isinstance(e, SIGNALS):
            return self._contact(self._bit(e), ContactType.NO if value else ContactType.NC)
        if isinstance(e, Constant):
            return Series() if e.value == value else Parallel()
        if isinstance(e, Not):
            return self._network(e.arg, not value)
        if isinstance(e, (Equal, NotEqual)):
            same = isinstance(e, Equal) == value
            return _parallel(_series([self._network(e.left, v), self._network(e.right, v == same)])
                             for v in (True, False))
        parts = [self._network(a, value) for a in e.args]
        return _series(parts) if isinstance(e, And) == value else _parallel(parts)

    def _bit(self, signal: Signal) -> str:
        return self.done_bits[signal.id] if isinstance(signal, (TimerDone, CounterDone)) else signal.id

    def _component(self, name: str) -> dict:
        address = self.addresses[name]
        return {"name": name, "address": address, "type": _TYPES[address[0]],
                "description": self.descriptions.get(name, "")}

    def _contact(self, name: str, kind: ContactType = ContactType.NO) -> Contact:
        return Contact(contact=kind, **self._component(name))

    # -- rungs ---------------------------------------------------------

    def _draw(self, e: Equation) -> None:
        start = self._network(expand_edges(e.start)) if e.start else None
        blocks = [expand_edges(b.when) for b in e.blocks]
        permits = _series(self._network(b, False) for b in blocks)
        logic = LogicBlock(
            type=_logic_type(e, start), latching=e.held, timer=self._timer(e), counter=self._counter(e),
            start_conditions=_names(start) if start else [], stop_conditions=_names(permits) if e.stops else [])

        written = e.as_drawn(self.done_bits)
        if self.latching == LatchStyle.SET_RESET and e.held and start:
            # The (R) rung comes directly after the (S) rung, so the stop wins when both conduct.
            title = e.title.removesuffix(" with seal-in")
            self._add(e, logic, start, f"{title}: set", f"SET {e.target} WHEN {to_text(written.start)}", CoilType.SET)
            if blocks:
                self._add(e, logic, _parallel(self._network(b) for b in blocks), f"{title}: reset",
                          f"RESET {e.target} WHEN {' OR '.join(to_text(b.when, 'OR') for b in written.blocks)}", CoilType.RESET)
            return

        # What must not be bypassed comes first, in series with every way of switching on.
        first = sorted(permits.items if isinstance(permits, Series) else [permits],
                       key=lambda item: not isinstance(item, Contact))
        on = [start] if start else []
        on += [self._contact(e.target)] if e.held else []
        self._add(e, logic, _series([*first, _parallel(on) if on else Series()]), e.title, written.text)

    def _add(self, e: Equation, logic: LogicBlock, network: Network, title: str, expression: str,
             coil: CoilType = CoilType.NORMAL) -> None:
        number = len(self.rungs) + 1
        used = {s for o in self.ir.operations if o.id in e.operations for s in o.trace.statements}
        self.rungs.append(Rung(
            id=f"R{number}", number=number, description=title, expression=expression, network=network, logic=logic,
            outputs=[Coil(coil=coil, **self._component(e.target))], operations=list(e.operations),
            instructions=[Instruction(id=s.id, text=s.text) for s in self.ir.statements if s.id in used]))

    def _next(self, prefix: str) -> str:
        self.counts[prefix] += 1
        return f"{prefix}{self.counts[prefix] - 1}"

    def _timer(self, e: Equation) -> TimerConfig | None:
        return TimerConfig(id=e.timer.id, type=e.timer.type, preset=e.timer.preset,
                           name=self._next("T")) if e.timer else None

    def _counter(self, e: Equation) -> CounterConfig | None:
        if not e.counter:
            return None
        reset = self._network(expand_edges(e.counter.reset)) if e.counter.reset else None
        return CounterConfig(id=e.counter.id, type=e.counter.type, preset=e.counter.preset, reset=reset,
                             name=self._next("C"))


def _series(parts: Iterable[Network]) -> Network:
    """All parts must conduct. The same contact twice in a row of contacts adds nothing."""
    items: list[Network] = []
    for part in parts:
        items += [i for i in (part.items if isinstance(part, Series) else [part]) if i not in items]
    return items[0] if len(items) == 1 else Series(items=items)


def _parallel(parts: Iterable[Network]) -> Network:
    """One conducting part is enough."""
    branches: list[Network] = []
    for part in parts:
        branches += [b for b in (part.branches if isinstance(part, Parallel) else [part]) if b not in branches]
    if Series() in branches:
        return Series()
    return branches[0] if len(branches) == 1 else Parallel(branches=branches)


def _names(network: Network) -> list[str]:
    return list(dict.fromkeys(c.name for c in contacts(network)))


def _logic_type(e: Equation, start: Network | None) -> LogicType:
    if e.counter:
        return LogicType.COUNTER_CONTROL
    if e.timer:
        return LogicType.TIMER_CONTROL
    if start and e.stops and e.role == Role.OUTPUT:
        return LogicType.MOTOR_START_STOP
    if e.held:
        return LogicType.LATCH
    parts = start.items if isinstance(start, Series) else [start]
    if any(isinstance(p, Parallel) for p in parts):
        return LogicType.OR_LOGIC
    return LogicType.AND_LOGIC if len(parts) > 1 else LogicType.DIRECT_CONTROL
