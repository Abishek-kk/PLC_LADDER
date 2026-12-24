"""Context-aware instruction analysis: relationships, references, and sequencing."""

from __future__ import annotations

import re
from .parser import ParsedInstruction, ParsedEntity, ParsedAction
from .relationship_graph import RelationshipGraph, RelationshipEdge, RelType


_SEQUENTIAL_MARKERS = [
    r"\bthen\b", r"\bnext\b", r"\bafter\s+that\b", r"\bfollowing\s+this\b",
    r"\bsubsequently\b", r"\bfinally\b",
]

_CONCURRENT_PATTERN = re.compile(
    r"\bwhile\s+keeping\s+([\w\s]+?)\s+running\b"
    r"|\bkeeping\s+([\w\s]+?)\s+running\b"
    r"|\bsimultaneously\b"
    r"|\bat\s+the\s+same\s+time\b",
)

_DEPENDENCY_STOP_PATTERN = re.compile(
    r"\b(?:after|once|when)\s+([\w\s]+?)\s+(?:stops?|is\s+(?:off|stopped)|finishes?|completes?)\b"
)

_NEGATION_PATTERN = re.compile(
    r"\bdo\s+not\b|\bnot\s+start\b|\bdo\s*n'?t\b|\bmust\s+not\b|\binhibit\b|\bprevent\b"
)

_CONDITION_DEVICE_PATTERN = re.compile(
    r"\b(?:while|when|if|until)\s+(?:the\s+)?(.+?)\s+(?:is\s+)?(?:active|running|on|operat(?:es|ing)|working)\b"
)


def enrich_instructions(
    instructions: list[ParsedInstruction],
) -> list[ParsedInstruction]:
    if not instructions:
        return instructions

    for i, inst in enumerate(instructions):
        inst.execution_order = i + 1

    _resolve_references(instructions)
    _resolve_numbered_backrefs(instructions)
    _resolve_condition_devices(instructions)
    _resolve_level_conditions(instructions)
    _infer_detection_sensors(instructions)
    _resolve_negation(instructions)
    _extract_relationships(instructions)
    _clean_dependency_outputs(instructions)
    _handle_termination_groups(instructions)
    _mark_sequence_steps(instructions)
    _reevaluate_ambiguity(instructions)

    return instructions


def build_relationship_graph(instructions: list[ParsedInstruction]) -> RelationshipGraph:
    """Build a relationship graph from enriched instructions."""
    graph = RelationshipGraph()

    for inst in instructions:
        for out in inst.outputs:
            graph.add_node(out.canonical)
        for inp in inst.inputs:
            graph.add_node(inp.canonical)

    for inst in instructions:
        if not inst.outputs:
            continue
        primary_out = inst.outputs[0].canonical

        if inst.depends_on_output:
            rel = RelType.TEMPORAL if inst.timer else RelType.SEQUENTIAL
            if any(a.action_type == "STOP" for a in inst.actions):
                rel = RelType.DEPENDENCY
            graph.add_edge(RelationshipEdge(
                source=inst.depends_on_output,
                target=primary_out,
                rel_type=rel,
                contact_type=inst.depends_on_contact,
                timing=inst.timer.preset if inst.timer else None,
                description=inst.original,
            ))

        for inp in inst.inputs:
            if inp.canonical == inst.depends_on_output:
                continue
            has_stop = any(a.action_type == "STOP" for a in inst.actions)
            if has_stop:
                graph.add_edge(RelationshipEdge(
                    source=inp.canonical,
                    target=primary_out,
                    rel_type=RelType.TERMINATION,
                    contact_type=inp.contact_hint or "NC",
                    description=inst.original,
                ))
            else:
                graph.add_edge(RelationshipEdge(
                    source=inp.canonical,
                    target=primary_out,
                    rel_type=RelType.CONDITIONAL,
                    contact_type=inp.contact_hint or "NO",
                    description=inst.original,
                ))

        if inst.latching_requested:
            graph.add_edge(RelationshipEdge(
                source=primary_out,
                target=primary_out,
                rel_type=RelType.CONCURRENT,
                contact_type="NO",
                description=f"Seal-in for {primary_out}",
            ))

    graph.validate()
    return graph


# ------------------------------------------------------------------
# Reference resolution
# ------------------------------------------------------------------

def _resolve_references(instructions: list[ParsedInstruction]) -> None:
    """Resolve 'it', 'both motors', 'the second motor' to actual devices."""
    device_history: list[tuple[str, str]] = []

    for inst in instructions:
        text = inst.original.lower()

        this_devices: list[tuple[str, str]] = []
        for out in inst.outputs:
            this_devices.append((out.canonical, "output"))
        for inp in inst.inputs:
            this_devices.append((inp.canonical, "input"))

        if re.search(r"\bit\b", text):
            prior = [d for d in device_history if d not in this_devices]
            for canonical, dtype in reversed(prior):
                if dtype == "output" and not any(o.canonical == canonical for o in inst.outputs):
                    inst.outputs.append(ParsedEntity(
                        canonical=canonical,
                        original=f"{canonical.lower()} (resolved: it)",
                        span=(0, 0),
                    ))
                    break

        another_match = re.search(r"\banother\s+(\w+)\b", text)
        if another_match:
            ref_type = another_match.group(1).upper()
            existing = [c for c, _ in device_history if ref_type in c]
            max_num = 0
            for c in existing:
                parts = c.rsplit("_", 1)
                if len(parts) == 2 and parts[1].isdigit():
                    max_num = max(max_num, int(parts[1]))
            if max_num == 0:
                max_num = 1
            new_canonical = f"{ref_type}_{max_num + 1}"
            for entity_list in [inst.outputs, inst.inputs]:
                for e in entity_list:
                    base = e.canonical.rstrip("0123456789").rstrip("_")
                    if base == ref_type and "_" not in e.canonical[len(base):].lstrip("_").replace(str(max_num+1),""):
                        e.canonical = new_canonical
                        e.original = f"{e.original} (resolved: another → {new_canonical})"
                        break
                else:
                    continue
                break

        both_match = re.search(r"\bboth\s+(\w+s?)\b", text)
        if both_match:
            type_word = both_match.group(1).rstrip("s").upper()
            _SKIP_WORDS = {"WHEN", "THE", "ARE", "IF", "MOTOR", "SENSOR", "PUMP",
                           "CONVEYOR", "BUTTON", "AFTER", "UNTIL", "AT", "AND", "OR"}
            if type_word in _SKIP_WORDS and type_word not in {
                "MOTOR", "SENSOR", "PUMP", "CONVEYOR", "BUTTON"
            }:
                type_counts: dict[str, int] = {}
                for c, _ in device_history:
                    base = c.rstrip("0123456789").rstrip("_")
                    type_counts[base] = type_counts.get(base, 0) + 1
                if type_counts:
                    type_word = max(type_counts, key=type_counts.get)

            matching = list(dict.fromkeys(
                c for c, _ in device_history if type_word in c
            ))
            if not matching:
                matching = [f"{type_word}_1", f"{type_word}_2"]

            existing_in = [i for i in inst.inputs if type_word in i.canonical]
            existing_out = [o for o in inst.outputs if type_word in o.canonical]
            is_input_type = bool(existing_in) and not existing_out

            if is_input_type:
                for e in existing_in:
                    inst.inputs.remove(e)
                for canonical in matching:
                    if not any(i.canonical == canonical for i in inst.inputs):
                        inst.inputs.append(ParsedEntity(
                            canonical=canonical,
                            original=f"{canonical.lower()} (resolved: both)",
                            span=(0, 0),
                        ))
            else:
                for e in existing_out:
                    inst.outputs.remove(e)
                for canonical in matching:
                    if not any(o.canonical == canonical for o in inst.outputs):
                        inst.outputs.append(ParsedEntity(
                            canonical=canonical,
                            original=f"{canonical.lower()} (resolved: both)",
                            span=(0, 0),
                        ))

        all_match = re.search(r"\ball\s+(\w+s?)\b", text)
        if all_match:
            type_word = all_match.group(1).rstrip("s").upper()
            matching = list(dict.fromkeys(
                c for c, _ in device_history if type_word in c
            ))
            if matching:
                existing_out = [o for o in inst.outputs if type_word in o.canonical]
                for e in existing_out:
                    inst.outputs.remove(e)
                for canonical in matching:
                    if not any(o.canonical == canonical for o in inst.outputs):
                        inst.outputs.append(ParsedEntity(
                            canonical=canonical,
                            original=f"{canonical.lower()} (resolved: all)",
                            span=(0, 0),
                        ))

        if not inst.inputs and not inst.outputs:
            the_match = re.search(r"\bthe\s+(\w+)\b", text)
            if the_match:
                ref_word = the_match.group(1).upper()
                for canonical, dtype in reversed(device_history):
                    base = canonical.rstrip("0123456789").rstrip("_")
                    if ref_word in base or base in ref_word:
                        if dtype == "input" and not any(
                            i.canonical == canonical for i in inst.inputs
                        ):
                            inst.inputs.append(ParsedEntity(
                                canonical=canonical,
                                original=f"{canonical.lower()} (resolved: the)",
                                span=(0, 0),
                            ))
                        elif dtype == "output" and not any(
                            o.canonical == canonical for o in inst.outputs
                        ):
                            inst.outputs.append(ParsedEntity(
                                canonical=canonical,
                                original=f"{canonical.lower()} (resolved: the)",
                                span=(0, 0),
                            ))
                        break

        device_history.extend(this_devices)


def _resolve_numbered_backrefs(instructions: list[ParsedInstruction]) -> None:
    """Upgrade unnumbered devices when numbered instances of the same type exist."""
    numbered_bases: set[str] = set()
    for inst in instructions:
        for entities in [inst.inputs, inst.outputs]:
            for e in entities:
                parts = e.canonical.rsplit("_", 1)
                if len(parts) == 2 and parts[1].isdigit():
                    numbered_bases.add(parts[0])

    if not numbered_bases:
        return

    for inst in instructions:
        for entities in [inst.inputs, inst.outputs]:
            for e in entities:
                parts = e.canonical.rsplit("_", 1)
                is_numbered = len(parts) == 2 and parts[1].isdigit()
                if not is_numbered and e.canonical in numbered_bases:
                    e.canonical = f"{e.canonical}_1"
        if inst.depends_on_output in numbered_bases:
            inst.depends_on_output = f"{inst.depends_on_output}_1"


# ------------------------------------------------------------------
# Condition devices: "while Motor 2 is active" → input, not output
# ------------------------------------------------------------------

def _resolve_condition_devices(instructions: list[ParsedInstruction]) -> None:
    for inst in instructions:
        text = inst.original.lower()
        m = _CONDITION_DEVICE_PATTERN.search(text)
        if not m:
            continue
        ref = m.group(1).strip()
        for out in list(inst.outputs):
            if (_matches_device_ref(ref, out.canonical)
                    or ref.lower() in out.original.lower()):
                inst.outputs.remove(out)
                if not any(i.canonical == out.canonical for i in inst.inputs):
                    out.contact_hint = "NO"
                    inst.inputs.append(out)
                break


# ------------------------------------------------------------------
# Level sensor conditions (empty / full) — position-aware
# ------------------------------------------------------------------

def _resolve_level_conditions(instructions: list[ParsedInstruction]) -> None:
    for inst in instructions:
        level_inputs = [inp for inp in inst.inputs if "LEVEL_SENSOR" in inp.canonical]
        if not level_inputs:
            continue
        text = inst.original.lower()

        for inp in level_inputs:
            entity_pos = inp.span[0] if inp.span != (0, 0) else 0
            if entity_pos == 0 and inp.original:
                raw = inp.original.split("(")[0].strip().lower()
                p = text.find(raw)
                if p >= 0:
                    entity_pos = p
            after = text[entity_pos:]
            em = re.search(r"\b(?:empty|low|drained|below)\b", after)
            fm = re.search(r"\b(?:full|high|filled|overflow|above)\b", after)
            if em and (not fm or em.start() < fm.start()):
                inp.canonical = inp.canonical.replace("LEVEL_SENSOR", "LEVEL_LOW")
            elif fm:
                inp.canonical = inp.canonical.replace("LEVEL_SENSOR", "LEVEL_HIGH")
                inp.contact_hint = "NC"


# ------------------------------------------------------------------
# Relationship extraction
# ------------------------------------------------------------------

def _extract_relationships(instructions: list[ParsedInstruction]) -> None:
    output_map: dict[str, int] = {}
    for i, inst in enumerate(instructions):
        for out in inst.outputs:
            output_map[out.canonical] = i

    for i, inst in enumerate(instructions):
        text = inst.original.lower()

        dep = _DEPENDENCY_STOP_PATTERN.search(text)
        if dep:
            ref = dep.group(1).strip()
            matched_canonical = None
            for canonical in output_map:
                if _matches_device_ref(ref, canonical):
                    matched_canonical = canonical
                    break
            if not matched_canonical:
                for out in inst.outputs:
                    if _matches_device_ref(ref, out.canonical):
                        matched_canonical = out.canonical
                        break
            if matched_canonical:
                inst.depends_on_output = matched_canonical
                inst.depends_on_contact = "NC"
                dep_outs = [o for o in inst.outputs
                            if o.canonical == matched_canonical]
                other_outs = [o for o in inst.outputs
                              if o.canonical != matched_canonical]
                if other_outs and dep_outs:
                    inst.outputs = other_outs
                continue

        if i == 0:
            continue

        is_sequential = any(re.search(p, text) for p in _SEQUENTIAL_MARKERS)
        has_temporal = inst.timer is not None and not inst.inputs

        if is_sequential or has_temporal:
            for j in range(i - 1, -1, -1):
                if instructions[j].outputs:
                    inst.depends_on_output = instructions[j].outputs[0].canonical
                    inst.depends_on_contact = "NO"
                    break

        cm = _CONCURRENT_PATTERN.search(text)
        if cm:
            ref = (cm.group(1) or cm.group(2) or "").strip()
            if ref:
                for j in range(i):
                    for out in instructions[j].outputs:
                        if _matches_device_ref(ref, out.canonical):
                            instructions[j].latching_requested = True
                            break


def _clean_dependency_outputs(instructions: list[ParsedInstruction]) -> None:
    """Remove a device from outputs when it appears only as a dependency reference."""
    for inst in instructions:
        if not inst.depends_on_output:
            continue
        others = [o for o in inst.outputs if o.canonical != inst.depends_on_output]
        if others:
            inst.outputs = others


# ------------------------------------------------------------------
# Termination groups
# ------------------------------------------------------------------

def _handle_termination_groups(instructions: list[ParsedInstruction]) -> None:
    for inst in instructions:
        if not any(a.action_type == "STOP" for a in inst.actions):
            continue
        has_stop_input = any("STOP" in inp.canonical for inp in inst.inputs)
        if has_stop_input and len(inst.outputs) > 1:
            inst.latching_requested = True


# ------------------------------------------------------------------
# Sequence step detection
# ------------------------------------------------------------------

def _mark_sequence_steps(instructions: list[ParsedInstruction]) -> None:
    for inst in instructions:
        if inst.outputs and not inst.inputs:
            if inst.depends_on_output or inst.execution_order == 1:
                inst.is_sequence_step = True
                if not inst.actions:
                    inst.actions.append(ParsedAction(
                        action_type="START", original="(inferred: sequence)",
                    ))


# ------------------------------------------------------------------
# Ambiguity re-evaluation after enrichment
# ------------------------------------------------------------------

def _resolve_negation(instructions: list[ParsedInstruction]) -> None:
    """Handle 'do not start when X' by flipping the input contact to NC."""
    for inst in instructions:
        if _NEGATION_PATTERN.search(inst.original.lower()):
            for inp in inst.inputs:
                if not inp.contact_hint:
                    inp.contact_hint = "NC"


def _infer_detection_sensors(instructions: list[ParsedInstruction]) -> None:
    """Infer PRODUCT_SENSOR when 'detect' appears with product/object but no sensor input."""
    _DETECT_RE = re.compile(
        r"\bdetect(?:s|ed|ing)?\s+(?:the\s+|a\s+)?(?:product|object|part|item|piece)\b"
    )
    for inst in instructions:
        if _DETECT_RE.search(inst.original.lower()):
            if not any("SENSOR" in i.canonical for i in inst.inputs):
                inst.inputs.append(ParsedEntity(
                    canonical="PRODUCT_SENSOR",
                    original="product sensor (inferred: detect)",
                    span=(0, 0),
                ))
                if inst.is_ambiguous:
                    inst.is_ambiguous = False
                    inst.ambiguity_reason = ""


def _reevaluate_ambiguity(instructions: list[ParsedInstruction]) -> None:
    for inst in instructions:
        if inst.is_ambiguous and inst.outputs and (
            inst.inputs or inst.actions or inst.timer or inst.latching_requested
            or inst.depends_on_output or inst.is_sequence_step
        ):
            inst.is_ambiguous = False
            inst.ambiguity_reason = ""


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

def _matches_device_ref(text_ref: str, canonical: str) -> bool:
    norm = re.sub(r"[\s_]+", "_", text_ref.strip()).upper()
    canon = canonical.upper()
    return norm == canon or norm in canon or canon.replace("_", "") in norm.replace("_", "")
