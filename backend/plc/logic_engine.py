"""Ladder rung generator: draws validated Boolean equations as contacts, branches and coils.

It decides nothing about the logic: every rung conducts for exactly the signal values for
which its equation is true.
"""

from __future__ import annotations

from itertools import product
from typing import Iterable

from .boolean_engine import Equation, Role, build_equations, expand_edges
from .expressions import Expression, Paths, Signal, TimerDone, paths
from .ir import (
    PLCComponent, ComponentType, ContactType, LogicBlock, LogicType, Rung, TimerConfig, CounterConfig,
)
from .program_ir import DeviceRole, ProgramIR
from .sequence_engine import SequencePlan

Contact = tuple[str, ContactType]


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


def draw_rungs(ir: ProgramIR, equations: Iterable[Equation]) -> list[Rung]:
    return _Drawer(ir, list(equations)).rungs


class _Drawer:
    def __init__(self, ir: ProgramIR, equations: list[Equation]):
        self.addresses = assign_addresses(ir)
        self.timer_bits = {e.timer.id: e.target for e in equations if e.timer and e.role == Role.MEMORY}
        self.rungs: list[Rung] = []
        self.counts = {"T": 0, "C": 0}
        memory = [e.target for e in equations if e.role == Role.MEMORY]
        self.addresses |= {bit: f"M{i}" for i, bit in enumerate(memory)}
        for e in equations:
            self._draw(e)

    def _next(self, prefix: str) -> str:
        self.counts[prefix] += 1
        return f"{prefix}{self.counts[prefix] - 1}"

    def _contacts(self, e: Expression) -> list[list[Contact]]:
        """The parallel paths of series contacts that conduct when `e` is true."""
        found: Paths = paths(expand_edges(e))
        return [[(self._bit(signal), ContactType.NO if on else ContactType.NC) for signal, on in p] for p in found]

    def _bit(self, signal: Signal) -> str:
        return self.timer_bits[signal.id] if isinstance(signal, TimerDone) else signal.id

    def _draw(self, e: Equation) -> None:
        starts = self._contacts(e.start) if e.start else []
        permits: list[list[Contact]] = []
        for block in e.blocks:
            # NOT (A AND B OR C) conducts through (/A parallel to /B) in series with /C.
            factors = _all_must_conduct(self._contacts(block.when))
            permits += [f for f in factors if f not in permits]
        inputs, branches, branch_start = _network(starts, permits, e)

        timer = TimerConfig(type=e.timer.type, preset=e.timer.preset, name=self._next("T")) if e.timer else None
        counter = CounterConfig(type=e.counter.type, preset=e.counter.preset, name=self._next("C")) if e.counter else None
        block = LogicBlock(
            type=_logic_type(e, starts), latching=e.held, timer=timer, counter=counter,
            start_conditions=list(dict.fromkeys(n for p in starts for n, _ in p)),
            stop_conditions=list(dict.fromkeys(n for p in permits for n, _ in p)) if e.stops else [])
        self.rungs.append(Rung(
            number=len(self.rungs) + 1, description=e.title, logic=block, branch_start=branch_start,
            inputs=[self._component(c) for c in inputs],
            branches=[[self._component(c) for c in b] for b in branches],
            outputs=[PLCComponent(name=e.target, type=ComponentType.DIGITAL_OUTPUT, address=self.addresses[e.target])],
            operations=list(e.operations)))

    def _component(self, contact: Contact) -> PLCComponent:
        name, kind = contact
        return PLCComponent(name=name, type=ComponentType.DIGITAL_INPUT, contact=kind, address=self.addresses[name])


def _all_must_conduct(blocking: list[list[Contact]]) -> list[list[Contact]]:
    """One group of parallel contacts for every path that blocks: at least one of them must stay closed."""
    opposite = {ContactType.NO: ContactType.NC, ContactType.NC: ContactType.NO}
    return [[(name, opposite[kind]) for name, kind in path] for path in blocking]


def _network(starts: list[list[Contact]], permits: list[list[Contact]], e: Equation
             ) -> tuple[list[Contact], list[list[Contact]], int]:
    """Return (inputs, branches, branch_start).

    The rung conducts when inputs[:branch_start] conduct and either inputs[branch_start:]
    or any branch does. Stop contacts go before branch_start so a seal-in cannot bypass them.
    """
    series = [group[0] for group in permits if len(group) == 1]
    parallel = [group for group in permits if len(group) > 1]

    ways = [list(p) for p in starts]
    if [] in ways or (e.start is None and not e.held):
        ways = [[]]
    elif e.held:
        ways.append([(e.target, ContactType.NO)])

    if parallel:
        ways = [list(dict.fromkeys([*choice, *way])) for way in ways for choice in product(*parallel)]
    if not starts and e.held and not parallel:
        return series, ways, len(series)
    return series + ways[0], ways[1:], len(series)


def _logic_type(e: Equation, starts: list[list[Contact]]) -> LogicType:
    if e.counter:
        return LogicType.COUNTER_CONTROL
    if e.timer:
        return LogicType.TIMER_CONTROL
    if starts and e.stops and e.role == Role.OUTPUT:
        return LogicType.MOTOR_START_STOP
    if e.held:
        return LogicType.LATCH
    if len(starts) > 1:
        return LogicType.OR_LOGIC
    if starts and len(starts[0]) > 1:
        return LogicType.AND_LOGIC
    return LogicType.DIRECT_CONTROL
