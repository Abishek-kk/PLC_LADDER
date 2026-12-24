"""Rule-based PLC logic engine: converts the semantic IR into ladder rungs."""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import product

from .ir import (
    PLCComponent, ComponentType, ContactType, LogicBlock, LogicType,
    Rung, TimerConfig, CounterConfig, TimerType,
)
from .program_ir import (
    ActionType, Counter, DeviceRole, Operation, ProgramIR, SignalState, Timer, Trigger,
)

Contact = tuple[str, ContactType]  # (device id, contact that conducts in the required state)

_OFF_ACTIONS = (ActionType.TURN_OFF, ActionType.RESET)


@dataclass
class _DeviceLogic:
    """Everything that decides whether one output is energised."""
    output: str
    starts: list[list[Contact]] = field(default_factory=list)  # OR of series groups
    permits: list[list[Contact]] = field(default_factory=list)  # AND of parallel groups
    held: bool = False
    timer: Timer | None = None
    counter: Counter | None = None
    has_stop: bool = False
    operations: list[str] = field(default_factory=list)


def unsupported_devices(ir: ProgramIR) -> dict[str, str]:
    """Devices whose IR is valid but which the rung model cannot reproduce faithfully."""
    reasons: dict[str, str] = {}
    for target in _targets(ir):
        on = ir.operations_on(target, ActionType.TURN_ON)
        off = ir.operations_on(target, *_OFF_ACTIONS)
        blocks = off + ir.operations_on(target, ActionType.INHIBIT)
        state = ir.on_state(target)
        timed_on = [o for o in on if ir.timer_of(o)]
        timed_off = [o for o in blocks if ir.timer_of(o)]
        own_timers = {ir.timer_of(o).id for o in timed_on}

        waits_on_itself = any(
            ir.condition(c).source == target for o in on + blocks for alt in ir.device_trigger(o) for c in alt)
        if waits_on_itself:
            reasons[target] = "it has to switch itself off after running, which needs a run-time timer."
        elif timed_on and (timed_off or len(on) > 1):
            reasons[target] = "it needs more than one start or stop delay, and a rung can hold only one timer."
        elif timed_off and (len(blocks) > 1 or (state and state.while_conditions)):
            reasons[target] = "a delayed stop cannot be combined with an immediate stop on the same rung."
        elif any(ir.counter_of(o) for o in on) and (len(on) > 1 or blocks or (state and state.held)):
            reasons[target] = "a counter cannot yet be combined with other start or stop conditions."
        for o in ir.operations:
            if o.action == ActionType.RESET and any(
                    ir.counter_of(x) and ir.counter_of(x).id == o.target for x in on):
                reasons[target] = "the counter reset cannot be generated yet."
            if o.action == ActionType.RESET and o.target in own_timers and not o.trigger:
                reasons[target] = "the timer reset does not say when it applies."
    return reasons


def assign_addresses(ir: ProgramIR) -> dict[str, str]:
    """One address per physical device, so every contact and coil for it agrees."""
    addresses: dict[str, str] = {}
    counts = {"I": 0, "Q": 0}
    for d in ir.devices:
        prefix = "Q" if d.role == DeviceRole.OUTPUT else "I"
        addresses[d.id] = f"{prefix}{counts[prefix]}"
        counts[prefix] += 1
    return addresses


def build_rungs(ir: ProgramIR, withheld: set[str] | frozenset[str] = frozenset()) -> list[Rung]:
    """Convert a validated IR into ladder rungs, one output at a time."""
    builder = _RungBuilder(assign_addresses(ir))
    for target in _targets(ir):
        if target not in withheld:
            builder.add(_device_logic(ir, target))
    return builder.rungs


def _targets(ir: ProgramIR) -> list[str]:
    outputs = {d.id for d in ir.devices if d.role == DeviceRole.OUTPUT}
    operated = [o.target for o in ir.operations if o.target in outputs]
    return list(dict.fromkeys(operated + [s.subject for s in ir.states if s.held]))


def _contacts(ir: ProgramIR, trigger: Trigger, conducting: bool = True) -> list[list[Contact]]:
    """`conducting=False` yields contacts that open when the condition becomes true."""
    def contact(cid: str) -> Contact:
        c = ir.condition(cid)
        return c.source, ContactType.NO if (c.state == SignalState.ON) == conducting else ContactType.NC
    return [[contact(c) for c in alternative] for alternative in trigger]


def _device_logic(ir: ProgramIR, target: str) -> _DeviceLogic:
    logic = _DeviceLogic(target)
    state = ir.on_state(target)
    logic.held = bool(state and state.held)
    if state and state.while_conditions:
        # AND of ORs of the while-conditions, so each factor can sit in series.
        for factor in product(*_contacts(ir, state.while_conditions)):
            _add_unique(logic.permits, list(dict.fromkeys(factor)))

    for op in ir.operations_on(target, ActionType.TURN_ON):
        logic.operations.append(op.id)
        logic.timer = ir.timer_of(op) or logic.timer
        logic.counter = ir.counter_of(op) or logic.counter
        for group in _contacts(ir, ir.device_trigger(op)) or [[]]:
            _add_unique(logic.starts, group)

    blocking: list[Operation] = ir.operations_on(target, *_OFF_ACTIONS, ActionType.INHIBIT)
    if logic.timer:
        blocking += [o for o in ir.operations
                     if o.action == ActionType.RESET and o.target == logic.timer.id]
    for op in blocking:
        logic.operations.append(op.id)
        logic.has_stop |= op.action != ActionType.INHIBIT
        if ir.timer_of(op):
            # "Stop N seconds after S" is an off-delay on the output.
            logic.timer = ir.timer_of(op).model_copy(update={"type": TimerType.TOF})
        for group in _contacts(ir, ir.device_trigger(op), conducting=False):
            _add_unique(logic.permits, group)
    return logic


def _add_unique(groups: list, group: list) -> None:
    if group not in groups:
        groups.append(group)


def _network(logic: _DeviceLogic, held: bool, seal: Contact) -> tuple[list[Contact], list[list[Contact]], int]:
    """Return (inputs, branches, branch_start).

    The rung conducts when inputs[:branch_start] conduct and either inputs[branch_start:]
    or any branch does. Stop contacts go before branch_start so a seal-in cannot bypass them.
    """
    series = [group[0] for group in logic.permits if len(group) == 1]
    parallel = [group for group in logic.permits if len(group) > 1]

    paths = [list(p) for p in logic.starts]
    always_on = [] in paths or (not paths and not held)
    if always_on:
        paths = [[]]
    elif held:
        paths.append([seal])

    if parallel:
        paths = [list(dict.fromkeys([*choice, *path])) for path in paths for choice in product(*parallel)]
    if not logic.starts and held and not parallel:
        return series, paths, len(series)
    return series + paths[0], paths[1:], len(series)


class _RungBuilder:
    def __init__(self, addresses: dict[str, str]):
        self.addresses = dict(addresses)
        self.rungs: list[Rung] = []
        self.counts = {"T": 0, "C": 0, "M": 0}

    def _next(self, prefix: str) -> str:
        index = self.counts[prefix]
        self.counts[prefix] += 1
        return f"{prefix}{index}"

    def add(self, logic: _DeviceLogic) -> None:
        if logic.has_stop and not logic.permits and not logic.starts and not logic.held:
            return  # an unconditional stop on something nothing starts: the coil is simply never driven
        if logic.timer:
            self._add_timed(logic)
            return
        inputs, branches, start = _network(logic, logic.held, (logic.output, ContactType.NO))
        block = self._block(logic, self._logic_type(logic), latching=logic.held)
        if logic.counter:
            block.counter = CounterConfig(
                type=logic.counter.type, preset=logic.counter.preset, name=self._next("C"))
        self._emit(self._describe(logic), logic, inputs, branches, start, logic.output, block)

    def _add_timed(self, logic: _DeviceLogic) -> None:
        config = TimerConfig(type=logic.timer.type, preset=logic.timer.preset, name=self._next("T"))
        title = f"Timer control for {logic.output} ({config.type.value}, {config.preset}s)"
        triggered = bool(logic.starts) and [] not in logic.starts
        momentary = any("BUTTON" in name for group in logic.starts for name, _ in group)
        if triggered and (logic.has_stop or (momentary and config.type == TimerType.TON)):
            # The trigger may be released before the timer finishes, so a run bit holds the enable.
            bit = self._run_bit()
            inputs, branches, start = _network(logic, True, (bit, ContactType.NO))
            self._emit(f"Sequence activation for {logic.output}", logic, inputs, branches, start, bit,
                       self._block(logic, LogicType.LATCH, latching=True))
            block = LogicBlock(type=LogicType.TIMER_CONTROL, start_conditions=[bit], timer=config)
            self._emit(title, logic, [(bit, ContactType.NO)], [], 0, logic.output, block)
            return
        inputs, branches, start = _network(logic, False, (logic.output, ContactType.NO))
        block = self._block(logic, LogicType.TIMER_CONTROL, latching=False)
        block.timer = config
        self._emit(title, logic, inputs, branches, start, logic.output, block)

    def _run_bit(self) -> str:
        index = self.counts["M"]
        name = "RUN_SEQ" if index == 0 else f"RUN_SEQ_{index + 1}"
        self.addresses[name] = self._next("M")
        return name

    @staticmethod
    def _logic_type(logic: _DeviceLogic) -> LogicType:
        if logic.counter:
            return LogicType.COUNTER_CONTROL
        if logic.starts and logic.has_stop:
            return LogicType.MOTOR_START_STOP
        if logic.held:
            return LogicType.LATCH
        if len(logic.starts) > 1:
            return LogicType.OR_LOGIC
        if logic.starts and len(logic.starts[0]) > 1:
            return LogicType.AND_LOGIC
        return LogicType.DIRECT_CONTROL

    @staticmethod
    def _describe(logic: _DeviceLogic) -> str:
        if logic.counter:
            return f"Counter control for {logic.output} ({logic.counter.type.value}, preset={logic.counter.preset})"
        if logic.starts and logic.has_stop:
            title = f"Start/Stop control for {logic.output}"
        elif logic.has_stop:
            title = f"Stop control for {logic.output}"
        else:
            title = f"Start {logic.output}"
        return title + (" with seal-in" if logic.held else "")

    @staticmethod
    def _block(logic: _DeviceLogic, kind: LogicType, latching: bool) -> LogicBlock:
        return LogicBlock(
            type=kind, latching=latching,
            start_conditions=list(dict.fromkeys(n for g in logic.starts for n, _ in g)),
            stop_conditions=list(dict.fromkeys(n for g in logic.permits for n, _ in g)) if logic.has_stop else [])

    def _emit(self, description: str, logic: _DeviceLogic, inputs: list[Contact],
              branches: list[list[Contact]], branch_start: int, coil: str, block: LogicBlock) -> None:
        def contact(c: Contact) -> PLCComponent:
            return PLCComponent(name=c[0], type=ComponentType.DIGITAL_INPUT, contact=c[1],
                                address=self.addresses[c[0]])
        self.rungs.append(Rung(
            number=len(self.rungs) + 1, description=description, logic=block,
            inputs=[contact(c) for c in inputs],
            branches=[[contact(c) for c in b] for b in branches], branch_start=branch_start,
            outputs=[PLCComponent(name=coil, type=ComponentType.DIGITAL_OUTPUT, address=self.addresses[coil])],
            operations=list(logic.operations)))
