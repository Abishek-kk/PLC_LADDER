"""End-to-end pipeline: text → preprocessor → parser → IR → validator → ladder diagram."""

from __future__ import annotations

import re

from .preprocessor import preprocess
from .parser import parse_instruction, parse_compound_instruction, ParsedInstruction, ParsedAction, ParsedEntity
from .ir import LadderProgram, ClarificationIssue
from .context_engine import enrich_instructions, build_relationship_graph
from .logic_engine import build_rungs
from .ladder_generator import generate_diagram
from .validator import validate


def process_text(text: str) -> dict:
    """Full pipeline: takes raw transcript text and returns ladder program + diagram."""

    sentences = preprocess(text)

    if not sentences:
        return {
            "program": LadderProgram(
                issues=[ClarificationIssue(
                    message="No instructions could be extracted from the provided text.",
                    severity="error",
                    suggestion="Please provide clear PLC instructions, e.g. 'Start the motor when the start button is pressed.'",
                )]
            ).model_dump(),
            "diagram": {"elements": [], "rungs": [], "width": 700, "height": 100, "railX": 40, "rightRailX": 660},
            "parsed_sentences": [],
        }

    all_parsed: list[ParsedInstruction] = []
    for sentence in sentences:
        parsed = parse_compound_instruction(sentence)
        all_parsed.extend(parsed)

    all_parsed = enrich_instructions(all_parsed)
    rel_graph = build_relationship_graph(all_parsed)
    all_parsed = _split_mixed_actions(all_parsed)
    all_parsed = _merge_timer_sequences(all_parsed)
    _materialise_dependencies(all_parsed)

    ambiguous = [p for p in all_parsed if p.is_ambiguous]
    valid_parsed = [p for p in all_parsed if not p.is_ambiguous]

    rungs = build_rungs(valid_parsed)
    _fixup_cross_references(rungs)

    all_inputs = []
    all_outputs = []
    seen_in = set()
    seen_out = set()
    for rung in rungs:
        for inp in rung.inputs:
            if inp.name not in seen_in:
                all_inputs.append(inp)
                seen_in.add(inp.name)
        for branch in rung.branches:
            for inp in branch:
                if inp.name not in seen_in:
                    all_inputs.append(inp)
                    seen_in.add(inp.name)
        for out in rung.outputs:
            if out.name not in seen_out:
                all_outputs.append(out)
                seen_out.add(out.name)

    program = LadderProgram(
        rungs=rungs,
        all_inputs=all_inputs,
        all_outputs=all_outputs,
    )

    issues = validate(program)

    for amb in ambiguous:
        issues.append(ClarificationIssue(
            message=f"Could not interpret: \"{amb.original}\"",
            severity="warning",
            suggestion=amb.ambiguity_reason,
        ))

    program.issues = issues
    diagram = generate_diagram(program)

    parsed_info = []
    for p in all_parsed:
        parsed_info.append({
            "original": p.original,
            "inputs": [{"name": e.canonical, "original": e.original} for e in p.inputs],
            "outputs": [{"name": e.canonical, "original": e.original} for e in p.outputs],
            "actions": [{"type": a.action_type, "original": a.original} for a in p.actions],
            "logic_operators": p.logic_operators,
            "is_ambiguous": p.is_ambiguous,
            "ambiguity_reason": p.ambiguity_reason,
        })

    return {
        "program": program.model_dump(),
        "diagram": diagram,
        "parsed_sentences": parsed_info,
        "relationship_graph": rel_graph.to_dict(),
    }


def _merge_timer_sequences(instructions: list[ParsedInstruction]) -> list[ParsedInstruction]:
    """Merge consecutive sentences that together describe a timer-controlled sequence."""
    if len(instructions) <= 1:
        return instructions

    merged: list[ParsedInstruction | None] = list(instructions)

    _merge_incomplete_timers(merged)
    _merge_trigger_with_target(merged)
    _merge_stop_context(merged)

    return [inst for inst in merged if inst is not None]


def _merge_incomplete_timers(instructions: list[ParsedInstruction | None]) -> None:
    """Merge timer sentences that lack I/O with neighbours that provide them."""
    for i in range(len(instructions)):
        inst = instructions[i]
        if inst is None or not inst.timer:
            continue

        needs_output = not inst.outputs
        needs_input = not inst.inputs and not inst.actions

        if not needs_output and not needs_input:
            continue

        for j in _neighbor_indices(i, len(instructions)):
            neighbor = instructions[j]
            if neighbor is None:
                continue

            if needs_output and neighbor.outputs:
                _absorb_into(inst, neighbor)
                instructions[j] = None
                needs_output = False
            elif needs_input and (neighbor.inputs or
                                  any(a.action_type == "START" for a in neighbor.actions)):
                _absorb_into(inst, neighbor)
                instructions[j] = None
                needs_input = False

            if not needs_output and not needs_input:
                break


def _merge_trigger_with_target(instructions: list[ParsedInstruction | None]) -> None:
    """Merge START trigger sentences (no output) with output sentences (no input)."""
    for i in range(len(instructions)):
        inst = instructions[i]
        if inst is None:
            continue

        is_trigger = (inst.inputs and not inst.outputs
                      and any(a.action_type == "START" for a in inst.actions))
        if not is_trigger:
            continue

        for j in range(i + 1, min(i + 4, len(instructions))):
            other = instructions[j]
            if other is None:
                continue
            if other.outputs and not other.inputs:
                _absorb_into(inst, other)
                instructions[j] = None
                break


def _merge_stop_context(instructions: list[ParsedInstruction | None]) -> None:
    """If a STOP instruction lacks an output, infer it from nearby instructions."""
    all_outputs: list[str] = []
    for inst in instructions:
        if inst is not None:
            for out in inst.outputs:
                if out.canonical not in all_outputs:
                    all_outputs.append(out.canonical)

    for i in range(len(instructions)):
        inst = instructions[i]
        if inst is None:
            continue
        has_stop_signal = (any(a.action_type == "STOP" for a in inst.actions)
                          or any("STOP" in inp.canonical for inp in inst.inputs))
        if not inst.outputs and has_stop_signal and inst.inputs:
            if len(all_outputs) == 1:
                from .parser import ParsedEntity
                inst.outputs.append(ParsedEntity(
                    canonical=all_outputs[0],
                    original=all_outputs[0].lower() + " (inferred)",
                    span=(0, 0),
                ))
                inst.is_ambiguous = False
                inst.ambiguity_reason = ""


def _absorb_into(target: ParsedInstruction, source: ParsedInstruction) -> None:
    """Absorb components from source into target."""
    seen_in = {e.canonical for e in target.inputs}
    for inp in source.inputs:
        if inp.canonical not in seen_in:
            target.inputs.append(inp)
            seen_in.add(inp.canonical)

    seen_out = {e.canonical for e in target.outputs}
    for out in source.outputs:
        if out.canonical not in seen_out:
            target.outputs.append(out)
            seen_out.add(out.canonical)

    for act in source.actions:
        if not any(a.action_type == act.action_type for a in target.actions):
            target.actions.append(act)

    target.conditions.extend(source.conditions)

    if source.timer and not target.timer:
        target.timer = source.timer
    if source.counter and not target.counter:
        target.counter = source.counter
    if source.latching_requested:
        target.latching_requested = True

    target.original = target.original + ". " + source.original

    if target.outputs and (target.inputs or target.actions or target.timer):
        target.is_ambiguous = False
        target.ambiguity_reason = ""


def _split_mixed_actions(instructions: list[ParsedInstruction]) -> list[ParsedInstruction]:
    """Split instructions that have both START and STOP with multiple outputs."""
    from .dictionary import ACTIONS_START, ACTIONS_STOP
    result: list[ParsedInstruction] = []
    for inst in instructions:
        has_start = any(a.action_type == "START" for a in inst.actions)
        has_stop = any(a.action_type == "STOP" for a in inst.actions)
        if not (has_start and has_stop and len(inst.outputs) > 1):
            result.append(inst)
            continue

        text = inst.original.lower()
        stop_outs: list[ParsedEntity] = []
        start_outs: list[ParsedEntity] = []

        for out in inst.outputs:
            raw = out.original.split("(")[0].strip().lower()
            out_pos = text.find(raw)
            if out_pos < 0:
                out_pos = text.find(out.canonical.lower().replace("_", " "))
            if out_pos < 0 and "(resolved:" in out.original:
                ref_m = re.search(r"\(resolved:\s*(\w+)", out.original)
                if ref_m:
                    out_pos = text.find(ref_m.group(1).lower())
            before = text[:out_pos] if out_pos > 0 else ""
            last_stop = max((before.rfind(w) for w in ACTIONS_STOP), default=-1)
            last_start = max((before.rfind(w) for w in ACTIONS_START), default=-1)
            (stop_outs if last_stop > last_start else start_outs).append(out)

        for outs, action_type in [(stop_outs, "STOP"), (start_outs, "START")]:
            if not outs:
                continue
            new_inst = ParsedInstruction(
                original=inst.original,
                inputs=list(inst.inputs),
                outputs=outs,
                actions=[a for a in inst.actions if a.action_type == action_type],
                conditions=list(inst.conditions),
                logic_operators=list(inst.logic_operators),
                timer=inst.timer,
                counter=inst.counter,
                latching_requested=inst.latching_requested,
                execution_order=inst.execution_order,
                depends_on_output=inst.depends_on_output,
                depends_on_contact=inst.depends_on_contact,
                is_sequence_step=inst.is_sequence_step,
            )
            result.append(new_inst)

    return result


def _materialise_dependencies(instructions: list[ParsedInstruction]) -> None:
    """Convert depends_on_output into an actual input entity so the logic engine uses it."""
    for inst in instructions:
        if not inst.depends_on_output:
            continue
        already = any(inp.canonical == inst.depends_on_output for inp in inst.inputs)
        if already:
            continue
        inst.inputs.insert(0, ParsedEntity(
            canonical=inst.depends_on_output,
            original=f"{inst.depends_on_output.lower()} (sequence)",
            span=(0, 0),
            contact_hint=inst.depends_on_contact,
        ))


def _fixup_cross_references(rungs) -> None:
    """Ensure input contacts that reference output coils share the same address."""
    output_addresses: dict[str, str] = {}
    for rung in rungs:
        for out in rung.outputs:
            if out.name not in output_addresses:
                output_addresses[out.name] = out.address

    for rung in rungs:
        for inp in rung.inputs:
            if inp.name in output_addresses:
                inp.address = output_addresses[inp.name]
        for branch in rung.branches:
            for inp in branch:
                if inp.name in output_addresses:
                    inp.address = output_addresses[inp.name]


def _neighbor_indices(i: int, length: int):
    """Generate neighbor indices in preference order: forward first, then backward."""
    for offset in [1, -1, 2, -2, 3]:
        j = i + offset
        if 0 <= j < length:
            yield j
