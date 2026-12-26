"""End-to-end pipeline: text → preprocessor → parser → context → semantic IR → validated Boolean equations → rungs →
diagram. The rungs and the diagram are compared with the equations before anything is returned."""

from __future__ import annotations

import re

from .preprocessor import preprocess
from .parser import parse_compound_instruction, ParsedInstruction, ParsedEntity
from .ir import ClarificationIssue, ComponentType, LadderProgram, LatchStyle, PLCComponent, PowerUp, Rung
from .program_ir import DeviceRole, ProgramIR
from .binding import WHOLE_PROCESS
from .context_engine import enrich_instructions
from .counting import find_counts, mentions_counting
from .durations import begins_with_delay, is_wait
from .flashing import flashes_of, move_adjectives, read_flashing
from .ir_builder import build_ir, relationship_graph
from .ir_validator import IRReport, validate_ir, withhold_rungs
from .logic_engine import assign_addresses, draw_rungs
from .ladder_generator import generate_diagram
from .ladder_validator import check_ladder
from .memory_engine import memory_map
from .memory_grammar import read_rule
from .names import LIGHT, Kind, tell_devices_apart
from .timer_engine import timer_table
from .validator import validate

# "Press Start again for the next bottle" repeats an earlier command: it is not the condition of the sentence after it.
_PRESS_AGAIN = re.compile(r"\bpress(?:es|ing|ed)?\b.*(?:\bagain\b|\bfor\s+(?:the\s+next|each|every)\b)")


def process_text(text: str, latching: LatchStyle | str = LatchStyle.SEAL_IN,
                 power_up: PowerUp | str = PowerUp.INITIAL_VALUES) -> dict:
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
            "diagram": generate_diagram(LadderProgram()),
            "parsed_sentences": [],
        }

    names = tell_devices_apart(move_adjectives(sentences))
    flashes = read_flashing(names.sentences)
    names.problems += [(i, reason, LIGHT) for i, reason in flashes.problems]
    names.sentences = flashes.sentences
    flashing: list[tuple[str, str, float, float, str, str]] = []
    all_parsed: list[ParsedInstruction] = []
    unclear: list[tuple[str, str, Kind | None]] = []
    said: dict[str, str] = {}
    for i, sentence in enumerate(names.sentences):
        unclear += [(f"S{len(all_parsed) + 1}", reason, kind) for at, reason, kind in names.problems if at == i]
        parsed = parse_compound_instruction(sentence)
        as_said = [p.original for p in parse_compound_instruction(sentences[i])] if sentence != sentences[i] else []
        if len(as_said) == len(parsed):
            said |= {f"S{len(all_parsed) + n}": text for n, text in enumerate(as_said, 1)}
        flashing += [(f"S{len(all_parsed) + n}", names.say(light), *how) for at, light, *how in flashes.found if at == i
                     for n, p in enumerate(parsed, 1) if len(parsed) == 1 or any(o.canonical == light for o in p.outputs)]
        all_parsed.extend(parsed)

    all_parsed = enrich_instructions(all_parsed, names.words())
    all_parsed = _merge_timer_sequences(all_parsed)

    ir = names.restore(build_ir(all_parsed), unclear, said)
    ir.flashes = flashes_of(ir, flashing)
    report = validate_ir(ir, PowerUp(power_up))
    sequences = report.sequences.plans
    program, diagram = _checked_ladder(ir, report, LatchStyle(latching))
    program.all_inputs, program.all_outputs = _component_lists(ir, program.rungs)
    program.issues = validate(program) + report.issues

    parsed_info = []
    for p in all_parsed:
        reasons = [u.reason for u in ir.unresolved if u.statement in {f"S{order}" for order, _ in p.sources}]
        parsed_info.append({
            "original": ". ".join(said.get(f"S{order}", names.say(text)) for order, text in p.sources),
            "inputs": [{"name": names.say(e.canonical), "original": names.say(e.original)} for e in p.inputs],
            "outputs": [{"name": names.say(e.canonical), "original": names.say(e.original)} for e in p.outputs],
            "actions": [{"type": a.action_type, "original": a.original} for a in p.actions],
            "logic_operators": p.logic_operators,
            "is_ambiguous": bool(reasons),
            "ambiguity_reason": reasons[0] if reasons else "",
        })

    return {
        "program": program.model_dump(),
        "diagram": diagram,
        "parsed_sentences": parsed_info,
        "relationship_graph": relationship_graph(ir).to_dict() if report.structurally_valid else {
            "nodes": [], "edges": [], "issues": []},
        "ir": ir.model_dump(mode="json"),
        "ir_validation": {"status": report.status, "withheld": report.withheld},
        "ladder_validation": {"checked_rungs": len(program.rungs), "notation": program.notation},
        "sequences": [p.model_dump(mode="json") for p in sequences],
        "logic": [e.model_dump(mode="json") for e in report.equations],
        "timers_counters": [t.model_dump(mode="json") for t in timer_table(ir, report.equations, sequences, program.rungs)],
        "memory": memory_map(ir, report.equations, sequences, program.rungs, report.power_up).model_dump(mode="json"),
    }


def _checked_ladder(ir: ProgramIR, report: IRReport, latching: LatchStyle) -> tuple[LadderProgram, dict]:
    """The rungs and their drawing. Whatever does not say the same as its equation is taken out and never shown."""
    while True:
        program = LadderProgram(rungs=draw_rungs(ir, report.equations, latching), incomplete=report.status != "valid",
                                withheld=list(report.withheld))
        diagram = generate_diagram(program)
        faults = check_ladder(ir, report.equations, program.rungs, diagram)
        if not faults:
            return program, diagram
        withhold_rungs(ir, report, {f.target: f.reason for f in reversed(faults)})  # the first reason counts


def _component_lists(ir: ProgramIR, rungs: list[Rung]) -> tuple[list[PLCComponent], list[PLCComponent]]:
    """Components used on rungs, plus identified devices whose rung was withheld."""
    contacts = [c for r in rungs for c in r.contacts]
    coils = [c for r in rungs for c in r.outputs]
    addresses = assign_addresses(ir)
    operated = {o.target for o in ir.operations} | {s.subject for s in ir.states if s.held}
    for d in ir.devices:
        component = PLCComponent(
            name=d.id, address=addresses[d.id],
            type=ComponentType.DIGITAL_OUTPUT if d.role == DeviceRole.OUTPUT else ComponentType.DIGITAL_INPUT)
        if d.role == DeviceRole.INPUT:
            contacts.append(component)
        elif d.id in operated:
            coils.append(component)

    def unique(components: list[PLCComponent]) -> list[PLCComponent]:
        """Real devices only: memory bits (M...) exist on the rungs, not on the machine."""
        return list({c.name: c for c in reversed(components) if not c.address.startswith("M")}.values())[::-1]
    return unique(contacts), unique(coils)


def _merge_timer_sequences(instructions: list[ParsedInstruction]) -> list[ParsedInstruction]:
    """Merge consecutive sentences that together describe a timer-controlled sequence."""
    if len(instructions) <= 1:
        return instructions

    # "must not restart after a power failure" neither completes another sentence nor is completed by one.
    rules = [i for i in instructions if read_rule(i.original, [e.canonical for e in i.inputs])]
    # "Count every product detected by Sensor 1" is complete as well, and commands no device.
    alone = [i for i in instructions if i not in rules and not i.outputs
             and (mentions_counting(i.original.lower()) or not i.timer and _PRESS_AGAIN.search(i.original.lower()))]
    merged: list[ParsedInstruction | None] = [i for i in instructions if i not in rules and i not in alone]

    _merge_incomplete_timers(merged)
    _merge_trigger_with_target(merged)
    _merge_stop_context(merged)

    return sorted([inst for inst in merged if inst is not None] + alone, key=lambda i: i.execution_order) + rules


def _merge_incomplete_timers(instructions: list[ParsedInstruction | None]) -> None:
    """Merge timer sentences that lack I/O with neighbours that provide them."""
    for i in range(len(instructions)):
        inst = instructions[i]
        if inst is None or not inst.timer:
            continue

        needs_output = not inst.outputs
        needs_input = not inst.inputs and not inst.actions and not inst.depends_on_output

        if not needs_output and not needs_input:
            continue

        waits = is_wait(inst.original)
        for j in _neighbor_indices(i, len(instructions)):
            neighbor = instructions[j]
            if neighbor is None:
                continue
            if waits and neighbor.outputs and (neighbor.inputs or j < i and not any(n and n.outputs for n in instructions[i + 1:])):
                # "Start the pump when Start is pressed. Wait 5 seconds.": the pump does not wait, and nothing else follows.
                inst.ambiguity_reason = ("Nothing follows this wait. Say what should happen after it, and say the condition of the next "
                                         "step before the wait.")
                break

            if needs_output and neighbor.outputs:
                if inst.inputs and (neighbor.inputs or neighbor.timer):
                    inst.outputs = list(neighbor.outputs)
                    inst.is_ambiguous, inst.ambiguity_reason = False, ""
                else:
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

        if WHOLE_PROCESS.search(inst.original.lower()):
            continue

        is_trigger = (inst.inputs and not inst.outputs
                      and any(a.action_type == "START" for a in inst.actions))
        if not is_trigger:
            continue

        for j in range(i + 1, min(i + 4, len(instructions))):
            other = instructions[j]
            if other is None:
                continue
            if find_counts(other.original.lower(), [], [o.span for o in other.outputs]):
                continue  # "Press Start. After 12 bottles, turn on the lamp.": it waits for the count, and not for Start as well
            if other.outputs and (not other.inputs or begins_with_delay(other.original)):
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
        if not inst.outputs and has_stop_signal and inst.inputs and not WHOLE_PROCESS.search(inst.original.lower()):
            if len(all_outputs) == 1:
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
    if source.latching_requested:
        target.latching_assumed = source.latching_assumed and (target.latching_assumed or not target.latching_requested)
        target.latching_requested = True

    if source.depends_on_output and not target.depends_on_output:
        target.depends_on_output = source.depends_on_output
        target.depends_on_contact = source.depends_on_contact

    target.notes += source.notes
    target.sources = sorted(target.sources + source.sources)
    target.execution_order = target.sources[0][0]
    target.original = ". ".join(text for _, text in target.sources)

    if target.outputs and (target.inputs or target.actions or target.timer):
        target.is_ambiguous = False
        target.ambiguity_reason = ""


def _neighbor_indices(i: int, length: int):
    """Generate neighbor indices in preference order: forward first, then backward."""
    for offset in [1, -1, 2, -2, 3]:
        j = i + offset
        if 0 <= j < length:
            yield j
