"""Rule-based PLC logic engine: converts parsed instructions into IR rungs."""

from __future__ import annotations

from .ir import (
    PLCComponent, ComponentType, ContactType, LogicBlock, LogicType,
    Rung, TimerConfig, CounterConfig, TimerType, CounterType,
)
from .parser import ParsedInstruction


_address_counters = {"I": 0, "Q": 0, "T": 0, "C": 0}


def _reset_addresses():
    global _address_counters
    _address_counters = {"I": 0, "Q": 0, "T": 0, "C": 0}


def _next_address(prefix: str) -> str:
    idx = _address_counters.get(prefix, 0)
    _address_counters[prefix] = idx + 1
    return f"{prefix}{idx}"


def _make_input(name: str, contact: ContactType = ContactType.NO, desc: str = "") -> PLCComponent:
    return PLCComponent(
        name=name,
        type=ComponentType.DIGITAL_INPUT,
        contact=contact,
        address=_next_address("I"),
        description=desc,
    )


def _make_output(name: str, desc: str = "") -> PLCComponent:
    return PLCComponent(
        name=name,
        type=ComponentType.DIGITAL_OUTPUT,
        address=_next_address("Q"),
        description=desc,
    )


def build_rungs(instructions: list[ParsedInstruction]) -> list[Rung]:
    """Convert a list of parsed instructions into ladder logic rungs."""
    _reset_addresses()
    rungs: list[Rung] = []
    rung_num = 1

    grouped = _group_related_instructions(instructions)

    for group in grouped:
        new_rungs = _process_group(group, rung_num)
        rungs.extend(new_rungs)
        rung_num += len(new_rungs)

    return rungs


def _group_related_instructions(
    instructions: list[ParsedInstruction],
) -> list[list[ParsedInstruction]]:
    """Group instructions that share outputs or form start/stop pairs."""
    if not instructions:
        return []

    groups: list[list[ParsedInstruction]] = []
    used = set()

    for i, inst in enumerate(instructions):
        if i in used:
            continue

        group = [inst]
        used.add(i)
        out_names = {o.canonical for o in inst.outputs}

        for j in range(i + 1, len(instructions)):
            if j in used:
                continue
            other_outs = {o.canonical for o in instructions[j].outputs}
            if out_names & other_outs:
                group.append(instructions[j])
                used.add(j)
                out_names |= other_outs

        groups.append(group)

    return groups


def _process_group(group: list[ParsedInstruction], start_num: int) -> list[Rung]:
    """Process a group of related instructions into rungs."""
    if len(group) == 1:
        return _process_single(group[0], start_num)

    return _process_start_stop_pair(group, start_num)


def _process_single(inst: ParsedInstruction, rung_num: int) -> list[Rung]:
    """Process a single instruction into one or more rungs."""
    if inst.is_ambiguous:
        return []

    has_start = any(a.action_type == "START" for a in inst.actions)
    has_stop = any(a.action_type == "STOP" for a in inst.actions)

    if inst.timer:
        return [_build_timer_rung(inst, rung_num)]

    if inst.counter:
        return [_build_counter_rung(inst, rung_num)]

    if has_start and has_stop and inst.inputs and inst.outputs:
        return _build_combined_start_stop_rung(inst, rung_num)

    if "OR" in inst.logic_operators and len(inst.inputs) >= 2:
        return [_build_or_rung(inst, rung_num)]

    if "AND" in inst.logic_operators and len(inst.inputs) >= 2:
        return [_build_and_rung(inst, rung_num)]

    if has_start and not has_stop and inst.inputs:
        return [_build_basic_start_rung(inst, rung_num)]

    if has_stop and not has_start and inst.inputs:
        return [_build_basic_stop_rung(inst, rung_num)]

    if inst.inputs and inst.outputs:
        return [_build_direct_rung(inst, rung_num)]

    return []


def _process_start_stop_pair(group: list[ParsedInstruction], start_num: int) -> list[Rung]:
    """Build a rung from a group of instructions sharing an output."""
    start_inputs: list[str] = []
    stop_inputs: list[str] = []
    output_name = None

    for inst in group:
        for out in inst.outputs:
            if output_name is None:
                output_name = out.canonical

        has_start = any(a.action_type == "START" for a in inst.actions)
        has_stop = any(a.action_type == "STOP" for a in inst.actions)

        if has_start:
            start_inputs.extend(inp.canonical for inp in inst.inputs)
        elif has_stop:
            stop_inputs.extend(inp.canonical for inp in inst.inputs)
        else:
            start_inputs.extend(inp.canonical for inp in inst.inputs)

    if not output_name:
        return []

    start_inputs = list(dict.fromkeys(start_inputs))
    stop_inputs = list(dict.fromkeys(stop_inputs))
    latching = any(getattr(inst, "latching_requested", False) for inst in group)

    if not stop_inputs and not latching:
        output = _make_output(output_name)
        rung_inputs = [_make_input(n, desc=f"Start: {n}") for n in start_inputs]
        return [Rung(
            number=start_num,
            description=f"Start {output_name}",
            inputs=rung_inputs,
            outputs=[output],
            logic=LogicBlock(
                type=LogicType.DIRECT_CONTROL,
                start_conditions=start_inputs,
            ),
        )]

    output = _make_output(output_name)
    rung_inputs = []
    branches = []

    for name in start_inputs:
        rung_inputs.append(_make_input(name, desc=f"Start: {name}"))

    if latching:
        seal_in = _make_input(output_name, desc=f"Seal-in contact for {output_name}")
        seal_in.address = output.address
        branches.append([seal_in])

    stop_components = [
        _make_input(name, contact=ContactType.NC, desc=f"Stop: {name}")
        for name in stop_inputs
    ]
    rung_inputs = stop_components + rung_inputs

    desc = f"Start/Stop control for {output_name}"
    if latching:
        desc += " with seal-in"

    return [Rung(
        number=start_num,
        description=desc,
        inputs=rung_inputs,
        outputs=[output],
        logic=LogicBlock(
            type=LogicType.MOTOR_START_STOP,
            start_conditions=start_inputs,
            stop_conditions=stop_inputs,
            latching=latching,
        ),
        branches=branches,
    )]


def _build_basic_start_rung(inst: ParsedInstruction, rung_num: int) -> Rung:
    output_name = inst.outputs[0].canonical if inst.outputs else "OUTPUT"
    output = _make_output(output_name)

    rung_inputs = []
    for inp in inst.inputs:
        rung_inputs.append(_make_input(inp.canonical, desc=f"Start: {inp.canonical}"))

    if inst.latching_requested:
        seal_in = _make_input(output_name, desc=f"Seal-in for {output_name}")
        seal_in.address = output.address
        return Rung(
            number=rung_num,
            description=f"Start {output_name} with seal-in",
            inputs=rung_inputs,
            outputs=[output],
            logic=LogicBlock(
                type=LogicType.LATCH,
                start_conditions=[i.canonical for i in inst.inputs],
                latching=True,
            ),
            branches=[[seal_in]],
        )

    return Rung(
        number=rung_num,
        description=f"Start {output_name}",
        inputs=rung_inputs,
        outputs=[output],
        logic=LogicBlock(
            type=LogicType.DIRECT_CONTROL,
            start_conditions=[i.canonical for i in inst.inputs],
        ),
    )


def _build_basic_stop_rung(inst: ParsedInstruction, rung_num: int) -> Rung:
    output_name = inst.outputs[0].canonical if inst.outputs else "OUTPUT"
    output = _make_output(output_name)

    rung_inputs = []
    for inp in inst.inputs:
        rung_inputs.append(_make_input(inp.canonical, contact=ContactType.NC, desc=f"Stop: {inp.canonical}"))

    branches = []
    if inst.latching_requested:
        seal_in = _make_input(output_name, desc=f"Seal-in contact for {output_name}")
        seal_in.address = output.address
        branches.append([seal_in])

    desc = f"Stop control for {output_name}"
    if inst.latching_requested:
        desc += " with seal-in"

    return Rung(
        number=rung_num,
        description=desc,
        inputs=rung_inputs,
        outputs=[output],
        logic=LogicBlock(
            type=LogicType.LATCH if inst.latching_requested else LogicType.DIRECT_CONTROL,
            stop_conditions=[i.canonical for i in inst.inputs],
            latching=inst.latching_requested,
        ),
        branches=branches,
    )


def _build_combined_start_stop_rung(inst: ParsedInstruction, rung_num: int) -> list[Rung]:
    """Both start and stop in one instruction — separate inputs by role."""
    output_name = inst.outputs[0].canonical if inst.outputs else "OUTPUT"
    output = _make_output(output_name)

    start_inputs = [i for i in inst.inputs if "STOP" not in i.canonical]
    stop_inputs = [i for i in inst.inputs if "STOP" in i.canonical]

    rung_inputs = []
    for inp in stop_inputs:
        rung_inputs.append(_make_input(inp.canonical, contact=ContactType.NC, desc=f"Stop: {inp.canonical}"))
    for inp in start_inputs:
        rung_inputs.append(_make_input(inp.canonical, desc=f"Start: {inp.canonical}"))

    branches = []
    if inst.latching_requested:
        seal_in = _make_input(output_name, desc=f"Seal-in contact for {output_name}")
        seal_in.address = output.address
        branches.append([seal_in])

    desc = f"Start/Stop control for {output_name}"
    if inst.latching_requested:
        desc += " with seal-in"

    return [Rung(
        number=rung_num,
        description=desc,
        inputs=rung_inputs,
        outputs=[output],
        logic=LogicBlock(
            type=LogicType.MOTOR_START_STOP,
            start_conditions=[i.canonical for i in start_inputs],
            stop_conditions=[i.canonical for i in stop_inputs],
            latching=inst.latching_requested,
        ),
        branches=branches,
    )]


def _build_and_rung(inst: ParsedInstruction, rung_num: int) -> Rung:
    output_name = inst.outputs[0].canonical if inst.outputs else "OUTPUT"
    output = _make_output(output_name)

    rung_inputs = []
    for inp in inst.inputs:
        rung_inputs.append(_make_input(inp.canonical, desc=f"AND: {inp.canonical}"))

    return Rung(
        number=rung_num,
        description=f"AND logic for {output_name}",
        inputs=rung_inputs,
        outputs=[output],
        logic=LogicBlock(
            type=LogicType.AND_LOGIC,
            start_conditions=[i.canonical for i in inst.inputs],
        ),
    )


def _build_or_rung(inst: ParsedInstruction, rung_num: int) -> Rung:
    output_name = inst.outputs[0].canonical if inst.outputs else "OUTPUT"
    output = _make_output(output_name)

    first_input = _make_input(inst.inputs[0].canonical, desc=f"OR: {inst.inputs[0].canonical}")
    branches = []
    for inp in inst.inputs[1:]:
        branches.append([_make_input(inp.canonical, desc=f"OR: {inp.canonical}")])

    return Rung(
        number=rung_num,
        description=f"OR logic for {output_name}",
        inputs=[first_input],
        outputs=[output],
        logic=LogicBlock(
            type=LogicType.OR_LOGIC,
            start_conditions=[i.canonical for i in inst.inputs],
        ),
        branches=branches,
    )


def _build_direct_rung(inst: ParsedInstruction, rung_num: int) -> Rung:
    output_name = inst.outputs[0].canonical if inst.outputs else "OUTPUT"
    output = _make_output(output_name)

    rung_inputs = []
    for inp in inst.inputs:
        rung_inputs.append(_make_input(inp.canonical))

    return Rung(
        number=rung_num,
        description=f"Direct control of {output_name}",
        inputs=rung_inputs,
        outputs=[output],
        logic=LogicBlock(
            type=LogicType.DIRECT_CONTROL,
            start_conditions=[i.canonical for i in inst.inputs],
        ),
    )


def _build_timer_rung(inst: ParsedInstruction, rung_num: int) -> Rung:
    output_name = inst.outputs[0].canonical if inst.outputs else "OUTPUT"
    output = _make_output(output_name)

    rung_inputs = []
    for inp in inst.inputs:
        rung_inputs.append(_make_input(inp.canonical))

    timer_type = TimerType(inst.timer.timer_type) if inst.timer else TimerType.TON
    preset = inst.timer.preset if inst.timer and inst.timer.preset else 5.0

    return Rung(
        number=rung_num,
        description=f"Timer control for {output_name} ({timer_type.value}, {preset}s)",
        inputs=rung_inputs,
        outputs=[output],
        logic=LogicBlock(
            type=LogicType.TIMER_CONTROL,
            start_conditions=[i.canonical for i in inst.inputs],
            timer=TimerConfig(type=timer_type, preset=preset, name=_next_address("T")),
        ),
    )


def _build_counter_rung(inst: ParsedInstruction, rung_num: int) -> Rung:
    output_name = inst.outputs[0].canonical if inst.outputs else "OUTPUT"
    output = _make_output(output_name)

    rung_inputs = []
    for inp in inst.inputs:
        rung_inputs.append(_make_input(inp.canonical))

    counter_type = CounterType(inst.counter.counter_type) if inst.counter else CounterType.CTU
    preset = inst.counter.preset if inst.counter and inst.counter.preset else 10

    return Rung(
        number=rung_num,
        description=f"Counter control for {output_name} ({counter_type.value}, preset={preset})",
        inputs=rung_inputs,
        outputs=[output],
        logic=LogicBlock(
            type=LogicType.COUNTER_CONTROL,
            start_conditions=[i.canonical for i in inst.inputs],
            counter=CounterConfig(type=counter_type, preset=preset, name=_next_address("C")),
        ),
    )
