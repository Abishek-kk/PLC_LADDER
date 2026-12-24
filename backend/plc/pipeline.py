"""End-to-end pipeline: text → preprocessor → parser → IR → validator → ladder diagram."""

from __future__ import annotations

from .preprocessor import preprocess
from .parser import parse_instruction, parse_compound_instruction, ParsedInstruction
from .ir import LadderProgram, ClarificationIssue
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

    ambiguous = [p for p in all_parsed if p.is_ambiguous]
    valid_parsed = [p for p in all_parsed if not p.is_ambiguous]

    rungs = build_rungs(valid_parsed)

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
    }
