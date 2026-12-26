"""Context-aware instruction analysis: relationships, references, and sequencing."""

from __future__ import annotations

import re
from .detection import name_the_sensors
from .dictionary import OUTPUT_LOOKUP
from .parser import ParsedInstruction, ParsedEntity, ParsedAction, named_outputs


# "Independently, start Motor 2 after 5 seconds" does not count from the step before it, but from something that has to be said.
_ON_ITS_OWN = re.compile(r"\bindependently\b(?!\s+(?:of|from)\b)")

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
    r"\b(?:after|once|when)\s+((?:(?!\b(?:after|once|when|if|while|until|unless)\b)[\w\s])+?)"  # one clause, not the next one
    r"\s+(?:stops?|is\s+(?:off|stopped)|finishes?|completes?)\b"
)

_NEGATION_PATTERN = re.compile(
    r"\bdo\s+not\b|\bnot\s+start\b|\bdo\s*n'?t\b|\bmust\s+not\b|\binhibit\b|\bprevent\b"
)

_CONDITION_DEVICE_PATTERN = re.compile(
    r"\b(?:while|when|if|until)\s+(?:the\s+)?((?:(?!\b(?:turn|switch|power|shut)\b)[^,;.])+?)\s+(?:is\s+)?(?:active|running|on|operat(?:es|ing)|working)\b"
)


def enrich_instructions(
    instructions: list[ParsedInstruction], names: dict[str, str] | None = None,
) -> list[ParsedInstruction]:
    """`names` says what the devices are called that were given a number, see `names`."""
    if not instructions:
        return instructions

    name_the_sensors(instructions, names or {})
    for i, inst in enumerate(instructions):
        inst.execution_order = i + 1
        inst.sources = [(i + 1, inst.original)]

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
    for inst in instructions:
        for e in inst.outputs:
            e.called = (names or {}).get(e.canonical, "")

    return instructions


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

        matching, named = _both_group(inst, text, device_history)
        if matching:
            is_input = named in inst.inputs if named else (matching[0], "input") in device_history
            entities = inst.inputs if is_input else inst.outputs
            if named:
                entities.remove(named)
            for canonical in matching:
                present = next((e for e in entities if e.canonical == canonical), None)
                if present:
                    present.original += " (resolved: both)"
                else:
                    entities.append(ParsedEntity(
                        canonical=canonical,
                        original=f"{canonical.lower()} (resolved: both)",
                        span=(0, 0),
                    ))

        for group in re.finditer(r"\ball\s+(?:of\s+)?(?:the\s+)?(\w+)\b", text):  # "stop all motors and all valves"
            word = group.group(1).rstrip("s")
            type_word = next((canonical for name, canonical in OUTPUT_LOOKUP if name == word), word.upper())
            # "all motors" includes motors that are only named in a later sentence.
            later = [o.canonical for i in instructions[instructions.index(inst) + 1:] for o in i.outputs]
            matching = list(dict.fromkeys(
                c for c in [c for c, _ in device_history] + later
                if type_word in c and (c != type_word or not any(d.startswith(f"{type_word}_") for d in later))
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

        # Record what the references resolved to, not the bare "motor" of "both motors".
        device_history += [(e.canonical, "output") for e in inst.outputs]
        device_history += [(e.canonical, "input") for e in inst.inputs]


def _both_group(
    inst: ParsedInstruction, text: str, history: list[tuple[str, str]],
) -> tuple[list[str], ParsedEntity | None]:
    """The devices 'both' stands for, and the entity that names their type ('both motors')."""
    m = re.search(r"\bboth\b(?:\s+of)?(?:\s+the\b)?\s*", text)
    if not m:
        return [], None
    named = next((e for e in inst.inputs + inst.outputs if e.span[0] == m.end() and e.span[1]), None)
    if named:
        if not named.original.lower().endswith("s"):
            return [], None  # "both Motor 3 and Motor 4" already names its devices
        base = named.canonical
        known = list(dict.fromkeys(c for c, _ in history if base in c))
        return known or [f"{base}_1", f"{base}_2"], named

    follows = re.match(r"(when|if|after|until|once|at|and|or|are|on|off)\b|[.,]|$", text[m.end():])
    if not follows:
        return [], None
    kind = "input" if follows.group(1) == "are" else "output"
    known = list(dict.fromkeys(c for c, dtype in history if dtype == kind))
    if len(known) != 2:
        bases = [c.rstrip("0123456789").rstrip("_") for c in known]
        known = [c for c, base in zip(known, bases) if bases.count(base) == 2]
    return (known if len(known) == 2 else []), None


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
        if (is_sequential or inst.timer is not None) and not _ON_ITS_OWN.search(text):
            previous = next((p.outputs[0].canonical for p in reversed(instructions[:i]) if p.outputs), "")
            if is_sequential or not inst.inputs:
                inst.depends_on_output = previous
            else:
                # The input can be what the delay counts from, or only a condition for the step. `binding` reads which one it is.
                inst.earlier_output = previous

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
        # In "after 5 seconds, stop both motors" the motor the delay counts from is also a target.
        others = [o for o in inst.outputs if o.canonical != inst.depends_on_output
                  or re.search(r"\(resolved: (?:both|all)\)", o.original)]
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
        if has_stop_input and len({o.canonical for o in named_outputs(inst)}) > 1:
            inst.latching_assumed = not inst.latching_requested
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
    """Whether the words name the device, or the other way round. "motor 11" is not Motor 1, and "off and" is no fan."""
    ref = re.sub(r"[\s_]+|(?<=[A-Z])(?=\d)", "_", text_ref.strip().upper())
    canon = canonical.upper()
    return any(re.search(rf"(?<![A-Z0-9]){re.escape(part)}(?!\d)", whole) for part, whole in ((ref, canon), (canon, ref)) if part)
