"""Strict validation of the semantic IR before any rung is generated."""

from __future__ import annotations

import math
import re
from collections import Counter as Tally
from dataclasses import dataclass, field

from .boolean_engine import Equation, Role, add_flashing, build_equations, clear_in_first_scan, lock_bit, unsupported_devices
from .boolean_validator import check_equations, check_flashing, impossible, outputs_using
from .durations import find_durations
from .expressions import Memory, any_of, satisfying_values, to_text
from .ir import ClarificationIssue, PowerUp
from .ir_builder import describe_trigger, device_role, relationship_graph, same_trigger
from .memory_engine import apply_power_rules, check_first_scan, check_memory, restarts_by_itself
from .names import kind_of
from .sequence_engine import Implementation, SequenceReport, plan_sequences
from .program_ir import (
    ActionType, Condition, ConditionKind, DeviceRole, MemoryRuleKind, Operation, OperationRole, ProgramIR, Resolution, SignalState,
    trigger_expression,
)


SHORTEST_USEFUL = 0.01  # seconds; a timer is only looked at once per scan, which often takes about this long
_ALL_MOTORS = re.compile(r"\b(?:all|every|each)\b(?:\s+(?:of|the|one|single|other))*\s+motors?\b")
_ROLES = {
    ActionType.TURN_ON: {OperationRole.EVENT, OperationRole.LEVEL, OperationRole.STEP},
    ActionType.INHIBIT: {OperationRole.REQUIREMENT, OperationRole.GLOBAL_STOP}, ActionType.TURN_OFF: {OperationRole.STOP, OperationRole.GLOBAL_STOP},
    ActionType.RESET: {OperationRole.RESET, OperationRole.STOP, OperationRole.GLOBAL_STOP}}


@dataclass
class IRReport:
    issues: list[ClarificationIssue] = field(default_factory=list)
    withheld: dict[str, str] = field(default_factory=dict)  # device id -> why it gets no rung
    structurally_valid: bool = True
    has_unresolved: bool = False
    sequences: SequenceReport = field(default_factory=SequenceReport)
    equations: list[Equation] = field(default_factory=list)  # checked; the only ones rungs may be drawn from
    power_up: PowerUp = PowerUp.INITIAL_VALUES
    retained: set[str] = field(default_factory=set)  # devices whose state, and counters whose count, is kept without power

    @property
    def status(self) -> str:
        if not self.structurally_valid:
            return "invalid"
        incomplete = self.has_unresolved or self.withheld or any(i.severity == "error" for i in self.issues)
        return "incomplete" if incomplete else "valid"

    def error(self, message: str, suggestion: str = "") -> None:
        self.issues.append(ClarificationIssue(message=message, severity="error", suggestion=suggestion))

    def warn(self, message: str, suggestion: str = "") -> None:
        issue = ClarificationIssue(message=message, severity="warning", suggestion=suggestion)
        if issue not in self.issues:
            self.issues.append(issue)

    def withhold(self, device: str, reason: str, suggestion: str = "") -> None:
        if device not in self.withheld:
            self.withheld[device] = reason
            self.error(f"No rung generated for {device}: {reason}", suggestion)


def validate_ir(ir: ProgramIR, power_up: PowerUp = PowerUp.INITIAL_VALUES) -> IRReport:
    report = IRReport(has_unresolved=bool(ir.unresolved), power_up=power_up)
    _check_structure(ir, report)
    if not report.structurally_valid:
        return report
    _check_unresolved(ir, report)
    _check_timers_and_counters(ir, report)
    _check_bare_numbers(ir, report)
    _check_device_logic(ir, report)
    _check_flashing_lights(ir, report)
    _check_runs_again(ir, report)
    report.sequences = plan_sequences(ir, report.withheld)
    for device, (reason, suggestion) in report.sequences.blocked.items():
        report.withhold(device, reason, suggestion)
    report.issues += report.sequences.issues
    for device, reason in unsupported_devices(ir, report.sequences.managed).items():
        report.withhold(device, reason)
    report.retained = apply_power_rules(ir, report.sequences.plans, report.withheld, report)
    _check_all_motors(ir, report)
    _check_always_on(ir, report)
    _report_readings(ir, report)
    _check_events(ir, report)
    _check_automatic_restart(ir, report)
    _check_starts_at_power_up(ir, report)
    _withhold_dependents(ir, report)
    _check_logic(ir, report)
    for issue in relationship_graph(ir).issues:
        if issue.message.startswith("Circular") and not set(issue.nodes) <= report.sequences.managed:
            report.warn(issue.message, "Give at least one of these devices an independent start condition.")
    return report


def _check_structure(ir: ProgramIR, report: IRReport) -> None:
    """Faults here mean the IR itself is broken, so nothing may be generated from it."""
    faults: list[str] = []
    for name in ("statements", "devices", "conditions", "timers", "counters",
                 "operations", "states", "relationships", "sequences"):
        for item_id, count in Tally(x.id for x in getattr(ir, name)).items():
            if count > 1:
                faults.append(f"Duplicate id '{item_id}' in {name}.")

    devices = {d.id for d in ir.devices}
    conditions = {c.id for c in ir.conditions}
    timers = {t.id for t in ir.timers}
    counters = {c.id for c in ir.counters}
    operations = {o.id for o in ir.operations}
    statements = {s.id for s in ir.statements}

    for d in ir.devices:
        if device_role(d.id) != d.role:
            faults.append(f"Device '{d.id}' is not a known {d.role.value.lower()} device.")

    sources = {ConditionKind.DEVICE_STATE: devices, ConditionKind.TIMER_DONE: timers,
               ConditionKind.LASTED: timers, ConditionKind.COUNTER_DONE: counters}
    for c in ir.conditions:
        if c.source not in sources[c.kind]:
            faults.append(f"Condition {c.id} refers to '{c.source}', which does not exist.")

    def check_trigger(owner: str, trigger) -> None:
        for alternative in trigger:
            if not alternative:
                faults.append(f"{owner} has an empty condition group.")
            for cid in alternative:
                if cid not in conditions:
                    faults.append(f"{owner} refers to condition '{cid}', which does not exist.")

    for t in ir.timers:
        check_trigger(t.id, t.enabled_by)
    for c in ir.counters:
        check_trigger(c.id, c.counts)

    outputs = {d.id for d in ir.devices if d.role == DeviceRole.OUTPUT}
    for o in ir.operations:
        check_trigger(o.id, o.trigger)
        check_trigger(o.id, o.required)
        if o.role not in _ROLES[o.action]:
            faults.append(f"{o.id} does not say how its trigger acts: {o.action.value} cannot be {o.role.value if o.role else 'without a role'}.")
        elif o.role == OperationRole.LEVEL and (state := ir.on_state(o.target)) and state.held:
            faults.append(f"{o.id} says that {o.target} follows its signal, but {state.id} says that it is stored.")
        valid = outputs | timers | counters if o.action == ActionType.RESET else outputs
        if o.target not in valid:
            faults.append(f"{o.id} cannot {o.action.value} '{o.target}': it is not a valid target.")
        if not o.trace.statements or not set(o.trace.statements) <= statements:
            faults.append(f"{o.id} cannot be traced to an original instruction.")
        if not set(o.trace.devices) <= devices:
            faults.append(f"{o.id} traces to a device that does not exist.")

    sequences = {s.id for s in ir.sequences}
    for s in ir.states:
        check_trigger(s.id, s.while_conditions)
        if s.subject not in devices | sequences:
            faults.append(f"State {s.id} describes '{s.subject}', which does not exist.")
        if not set(s.statements) <= statements:
            faults.append(f"State {s.id} refers to a statement that does not exist.")
        if not set(s.entered_by) | set(s.exited_by) <= operations:
            faults.append(f"State {s.id} refers to an operation that does not exist.")
    for c in ir.controls:
        check_trigger(f"The {c.kind.value} command", c.trigger)
        if c.statement not in statements:
            faults.append(f"The {c.kind.value} command refers to a statement that does not exist.")
    for r in ir.memory_rules:
        if r.statement not in statements or not set(r.devices) <= outputs:
            faults.append(f"The {r.kind.value} rule refers to a statement or output that does not exist.")
    for r in ir.relationships:
        if r.source not in operations | conditions or r.target not in operations:
            faults.append(f"Relationship {r.id} refers to an operation or condition that does not exist.")
    for s in ir.sequences:
        if not {o for step in s.steps for o in step} <= operations:
            faults.append(f"Sequence {s.id} refers to an operation that does not exist.")
    for u in [*ir.unresolved, *ir.questions]:
        if u.statement not in statements or not set(u.devices) <= devices:
            faults.append("An unresolved item refers to a statement or device that does not exist.")
    for f in ir.flashes:
        if f.device not in outputs or not f.statements or not set(f.statements) <= statements or not (f.on.preset and f.off.preset):
            faults.append(f"The flashing of '{f.device}' does not say which light, for how long, or where it was asked for.")
    for r in ir.restart_inhibits:
        check_trigger(f"The restart inhibition of {r.device}", r.signal)
        check_trigger(f"The restart inhibition of {r.device}", r.released_by)
        anew = any(m.kind == MemoryRuleKind.NEW_START and r.device in m.devices for m in ir.memory_rules)
        stops = {o.id for o in ir.ends_of(r.device) if o.role == OperationRole.GLOBAL_STOP or anew}
        if r.device not in outputs or not r.signal or not r.stopped_by or not set(r.stopped_by) <= stops:
            faults.append(f"The restart inhibition of '{r.device}' does not say which stop it belongs to, or which signal has to come again.")
    for device in dict.fromkeys(d for m in ir.memory_rules if m.kind == MemoryRuleKind.NEW_START and not faults for d in m.devices):
        inhibit = ir.restart_inhibit(device)
        waits_for = {c for a in inhibit.signal for c in a} if inhibit else set()
        pressed = {c.id for o in ir.operations_on(device, ActionType.TURN_ON) for a in ir.signal_trigger(o) for c in map(ir.condition, a)
                   if c.kind == ConditionKind.DEVICE_STATE and "BUTTON" in c.source and c.state == SignalState.ON and not c.edge}
        if any(satisfying_values(trigger_expression(ir, [[*a, c]])) is not None for c in pressed - waits_for
               for o in ir.ends_of(device) for a in ir.signal_trigger(o)):
            faults.append(f"{device} needs a new press of its start button after a stop, but nothing makes it wait for that.")
    for device in [d for d, n in Tally(r.device for r in ir.restart_inhibits).items() if n > 1]:
        faults.append(f"There are two restart inhibitions for '{device}'.")
    for t in ir.timers:
        waiting = [o for o in ir.operations if o.action == ActionType.TURN_ON and ir.timer_of(o) is t]
        if waiting and not t.enabled_by and not any(q.blocking and waiting[0].target in q.devices for q in ir.questions):
            faults.append(f"Nothing begins the delay {t.id} of {waiting[0].target}, and nobody is asked about it.")

    for fault in faults:
        report.error(f"Invalid IR: {fault}")
    report.structurally_valid = not faults


def _check_unresolved(ir: ProgramIR, report: IRReport) -> None:
    text = {s.id: s.text for s in ir.statements}
    used = {s for o in ir.operations for s in o.trace.statements}
    used |= {s for state in ir.states for s in state.statements}
    used |= {x.statement for x in [*ir.unresolved, *ir.controls, *ir.memory_rules]} | {s for c in ir.counters for s in c.statements}
    for sid in [s.id for s in ir.statements if s.id not in used]:
        report.error(f"An instruction was not carried into the program: \"{text[sid]}\"",
                     "Rephrase the instruction and generate again.")
    for u in ir.unresolved:
        report.warn(f"Could not interpret: \"{text[u.statement]}\"", u.reason)
        for device in u.devices:
            report.withhold(device, u.reason, "Rephrase the instruction and generate again.")
        if u.affects_stop and not u.devices:
            report.error(f"A stop or reset instruction was not understood: \"{text[u.statement]}\"",
                         f"The generated ladder does not include it. {u.reason}")
    for q in ir.questions:
        issue = ClarificationIssue(message=q.text, severity="error" if q.blocking else "warning",
                                   suggestion=f"From: \"{text[q.statement]}\". Say " + " or ".join(f"'{a}'" for a in q.answers) + ".")
        if issue not in report.issues:
            report.issues.append(issue)
    for q in [q for q in ir.questions if q.blocking]:
        for device in q.devices:
            report.withhold(device, f"this has to be answered first: {q.text}", "Say it in the instruction and generate again.")
        for d in [d.id for d in ir.devices if d.role == DeviceRole.OUTPUT]:  # part of a program is no program that could be run
            report.withhold(d, f"the question about {' and '.join(q.devices)} has to be answered first.")
    for o in ir.operations:
        if o.resolution == Resolution.ASSUMED:
            for note in o.notes:
                if not any(i.message == f"Assumption: {note}" for i in report.issues):
                    report.warn(f"Assumption: {note}", f"From: \"{text[o.trace.statements[0]]}\"")


def _check_timers_and_counters(ir: ProgramIR, report: IRReport) -> None:
    for o in ir.operations:
        for timer in [t for t in (ir.timer_of(o), *ir.lasting_of(o)) if t]:
            if timer.preset is None:
                report.withhold(o.target, "the timer has no duration.", "Specify the duration, e.g. '5 seconds'.")
            elif not math.isfinite(timer.preset) or timer.preset <= 0:
                report.withhold(o.target, "the timer preset must be greater than zero.")
            elif timer.preset < SHORTEST_USEFUL:
                report.warn(f"The time of {timer.text} for {o.target} is shorter than one scan of many PLCs, so it may last longer.",
                            "Check the scan time of your PLC.")
        for counter in ir.counters_of(o):
            if counter.preset is None:
                report.withhold(o.target, "the counter has no target count.", "Specify the count, e.g. '10 pieces'.")
            elif counter.preset <= 0:
                report.withhold(o.target, "the counter preset must be greater than zero.")
            itself = any(c.kind == ConditionKind.COUNTER_DONE and c.source == counter.id for r in ir.operations if r.target == counter.id
                         for a in r.trigger for c in map(ir.condition, a))
            if itself and o.action == ActionType.TURN_ON and not ir.timer_of(o) and not ((state := ir.on_state(o.target)) and state.held):
                report.withhold(o.target, f"its count goes back to zero in the moment it reaches {counter.preset}, so {o.target} would be on for one scan only.",
                                "Say how long it should be on, or let something else clear the count, for example Reset.")


def _check_bare_numbers(ir: ProgramIR, report: IRReport) -> None:
    """'Start the pump 5 after Start is pressed': pump number 5, or 5 seconds without the unit? It is asked, unless Pump 5 is named elsewhere."""
    for d in [d for d in ir.devices if d.instance is not None]:
        if any(x is not d and x.type == d.type and x.instance is not None for x in ir.devices):
            continue  # "Start Pump 1 ... Start the pump 2 after Pump 1 is running"
        name = d.type.lower().replace("_", " ").split()[-1]
        number = re.compile(rf"\b{name}\s+{d.instance}\b(?!\s*[.:]\d)")
        for s in ir.statements:
            text = s.text.lower()
            m = re.search(rf"\bthe\s+(?:\w+\s+)?({name}\s+{d.instance})\s+(?:after|later)\b", text)
            if not m or any(x.start == 0 for x in find_durations(text[m.end():].lstrip())) or any(
                    n.start() != m.start(1) for x in ir.statements for n in number.finditer(x.text.lower()) if x is s or x.text != s.text):
                continue
            for target in [d.id] if d.role == DeviceRole.OUTPUT else {o.target for o in ir.operations if s.id in o.trace.statements}:
                report.withhold(target, f"it is not clear whether '{d.instance}' in '{m.group()}' is the number of the {name} or a time without its unit.",
                                f"Say for example '{d.instance} seconds after' if it is a time, or '{name.title()} {d.instance}' without 'the' if it is "
                                "the number.")


def _check_device_logic(ir: ProgramIR, report: IRReport) -> None:
    for d in (d for d in ir.devices if d.role == DeviceRole.OUTPUT):
        on = ir.operations_on(d.id, ActionType.TURN_ON)
        off = ir.operations_on(d.id, ActionType.TURN_OFF, ActionType.RESET)
        inhibit = ir.operations_on(d.id, ActionType.INHIBIT)
        held = bool((state := ir.on_state(d.id)) and state.held)

        for o in on + off + inhibit:
            if impossible(ir, ir.signal_trigger(o)) or impossible(ir, ir.gate_of(o)):
                report.withhold(d.id, f"the condition of '{o.trace.normalized}' can never be true: it needs the same "
                                      "device to be on and off at once.", "Correct the condition.")
        for a in on:
            for b in off + inhibit:
                if same_trigger(ir, a, b) and a.trigger:
                    report.withhold(d.id, f"it is told to do opposite things under the same condition "
                                          f"({a.trace.normalized}; {b.trace.normalized}).")
        if on and any(not o.trigger for o in inhibit):
            report.withhold(d.id, "it is told to start and also told never to start.",
                            "Remove one of the two instructions, or say when it must not start.")
        if inhibit and not on:
            report.withhold(d.id, "it is only told when not to start; nothing starts it.",
                            f"Add a start condition for {d.id}.")
        if any(not o.trigger for o in off):
            if on or held:
                report.withhold(d.id, "a stop was requested without saying when it applies.",
                                "Say which button or sensor stops it.")
            else:
                report.warn(f"{d.id} is told to stop, but nothing ever starts it, so it needs no rung.")
        elif held and not on and off and any(set(o.trace.statements) & set(state.statements) and ir.operations_on(o.target, ActionType.TURN_ON)
                                             for o in ir.operations if o.target != d.id and o.trigger):
            # "If the guard door opens, stop the motor and keep the alarm on until Reset is pressed"
            report.withhold(d.id, "it is told to stay on, but nothing turns it on.", "Say 'turn it on and keep it on until ...'.")
        elif held and not on:
            report.warn(f"{d.id} has no start condition: it is told to keep running, but nothing starts it.", "Say what starts it.")
        elif off and not on:
            report.warn(f"{d.id} has a stop condition but no start condition.",
                        "Its rung only shows when it must be off: loaded as it is, it would be on at all other times, also right "
                        "after power-up. Say what starts it.")

    driven = {o.target for o in ir.operations if o.action == ActionType.TURN_ON}
    driven |= {s.subject for s in ir.states if s.held}
    for c in ir.conditions:
        device = ir.device(c.source)
        if device and device.role == DeviceRole.OUTPUT and device.id not in driven:
            report.warn(f"{device.id} is used as a condition, but no instruction turns it on.",
                        "Check that it is controlled elsewhere.")


def _check_runs_again(ir: ProgramIR, report: IRReport) -> None:
    """'Start the fan when Motor 1 starts and stop it when S2 is active': S2 goes off, and Motor 1 still runs. Does the fan come back?"""
    text = {s.id: s.text for s in ir.statements}
    ruled = {d for r in ir.memory_rules for d in r.devices}
    for on in ir.operations_of(ActionType.TURN_ON):
        for off in ir.operations_on(on.target, ActionType.TURN_OFF):
            if on.target in ruled or not set(on.trace.statements) & set(off.trace.statements) or ir.timer_of(on) or ir.timer_of(off):
                continue
            starts, stops = ([ir.condition(c) for a in ir.device_trigger(o) for c in a] for o in (on, off))
            if len(starts) == 1 and len(stops) == 1 and starts[0].transition and starts[0].state == SignalState.ON \
                    and ir.device(starts[0].source).role == DeviceRole.OUTPUT and ir.device(stops[0].source).role == DeviceRole.INPUT \
                    and "BUTTON" not in stops[0].source and not stops[0].edge:
                source, sensor, state = starts[0].source, stops[0].source, stops[0].state.value.lower()
                report.withhold(on.target, f"it is not said whether it may run again by itself when {sensor} is no longer {state} and {source} still runs "
                                           f"(\"{text[on.trace.statements[0]]}\").",
                                f"If it may, say 'run ... while {source} is running and {sensor} is {'not active' if state == 'on' else 'active'}'. If it must "
                                "stay off, add 'It must not restart until Start is pressed again.'")


def _check_all_motors(ir: ProgramIR, report: IRReport) -> None:
    """'Press Start to run the conveyor and Motor 1. Press Stop to stop all motors': a conveyor has a motor, but nobody has called it one."""
    said = [m.group() for o in ir.operations_of(ActionType.TURN_OFF) if kind_of(o.target) == "MOTOR"
            for s in ir.statements if s.id in o.trace.statements and (m := _ALL_MOTORS.search(s.text))]
    held = {s.subject for s in ir.states if s.held}
    for d in [d.id for d in ir.devices if said and kind_of(d.id) in ("CONVEYOR", "PUMP", "FAN") and d.id not in {*held, *report.sequences.managed}]:
        starts = ir.operations_on(d, ActionType.TURN_ON)
        by_button = [o for o in starts if any(kind_of(ir.condition(c).source).endswith("_BUTTON") for a in ir.device_trigger(o) for c in a)]
        if by_button and not ir.operations_on(d, ActionType.TURN_OFF):
            report.withhold(d, f"it is not clear whether '{said[0]}' includes {d}, and nothing else stops it.", "Say 'everything', or name each device.")


def _check_always_on(ir: ProgramIR, report: IRReport) -> None:
    """'Switch on the fan and the heater. Turn on the heater when Sensor 1 is active': always on, or only with the sensor? Joined, the sensor would
    do nothing."""
    text = {s.id: s.text for s in ir.statements}
    for d in [d.id for d in ir.devices if d.role == DeviceRole.OUTPUT and d.id not in {*report.withheld, *report.sequences.managed}]:
        starts = ir.operations_on(d, ActionType.TURN_ON)
        always = [o for o in starts if not ir.device_trigger(o) and not o.required and not ir.timer_of(o)]
        if always and (under := [o for o in starts if ir.device_trigger(o)]):
            report.withhold(d, f"it is switched on without a condition (\"{text[always[0].trace.statements[0]]}\") and also under a condition "
                               f"(\"{text[under[0].trace.statements[0]]}\"), which would then do nothing.",
                            "Say in one instruction when it must be on.")


def _check_flashing_lights(ir: ProgramIR, report: IRReport) -> None:
    """One light either flashes or is on. What waits for a flashing light waits for the flashing, and the user is told."""
    text = {s.id: s.text for s in ir.statements}
    for f in ir.flashes:
        steady = [o for o in ir.operations_on(f.device, ActionType.TURN_ON) if not set(o.trace.statements) & set(f.statements)]
        if steady:
            report.withhold(f.device, f"it is told to flash (\"{text[f.statements[0]]}\") and also to be on (\"{text[steady[0].trace.statements[0]]}\").",
                            "One light cannot do both. Use one light for each, or say in both sentences that it flashes.")
        if f.note:
            report.warn(f"Assumption: {f.note}", f"From: \"{text[f.statements[0]]}\". Say 'X seconds on and Y seconds off' if it is meant otherwise.")
        for o in [o for o in ir.operations if o.target != f.device and any(c.source == f.device for a in ir.device_trigger(o) for c in map(ir.condition, a))]:
            report.warn(f"{o.target} waits for the flashing of {f.device} as a whole, not for a single flash.", f"From: \"{text[o.trace.statements[0]]}\"")


def _report_readings(ir: ProgramIR, report: IRReport) -> None:
    """How an unstated hold or start was read. In a sequence the steps decide instead."""
    text = {s.id: s.text for s in ir.statements}
    for state in [s for s in ir.states if s.reading and s.subject not in {*report.withheld, *report.sequences.managed}]:
        report.warn(f"Assumption: {state.reading}", f"From: \"{text[state.statements[0]]}\"")
    for d in [d.id for d in ir.devices if d.id not in {*report.withheld, *report.sequences.managed}]:
        if any(not o.trigger and not ir.timer_of(o) for o in ir.operations_on(d, ActionType.TURN_ON)):
            report.warn(f"{d} is switched on without saying when: it is on as soon as the PLC runs, also when power returns.",
                        f"Say what starts it, for example 'Start {d.replace('_', ' ').title()} when Start is pressed'.")


def _check_events(ir: ProgramIR, report: IRReport) -> None:
    skipped = {*report.withheld, *report.sequences.managed}
    for o in [o for o in ir.operations if o.target not in skipped]:
        for alternative in ir.device_trigger(o):
            for c in map(ir.condition, alternative):
                if c.transition and c.state == SignalState.OFF and o.action == ActionType.TURN_ON:
                    report.warn(
                        f"{o.target} waits for '{c.text}', but the rung can only test that {c.source} is off, "
                        f"so it will also start if {c.source} has not run yet.",
                        "Review the start-up behaviour of this step.")


def _check_automatic_restart(ir: ProgramIR, report: IRReport) -> None:
    """A stop only lasts while its condition is true if whatever started the device is still on."""
    def stops(device: str):
        return ir.operations_on(device, ActionType.TURN_OFF, ActionType.RESET)

    def needs_new_event(start: Condition, stop: Operation) -> bool:
        """A button must be pressed again. A sensor may simply still be in the state that started the device."""
        if start.edge:
            return True
        if ir.device(start.source).role != DeviceRole.INPUT:
            return start.state == SignalState.OFF
        if "BUTTON" in start.source:
            return start.state == SignalState.ON
        return stop.role != OperationRole.GLOBAL_STOP

    skipped = {*report.withheld, *report.sequences.managed}
    for d in (d for d in ir.devices if d.role == DeviceRole.OUTPUT and d.id not in skipped):
        inhibit = ir.restart_inhibit(d.id)
        for stop in [o for o in stops(d.id) if not inhibit or o.id not in inhibit.stopped_by]:
            for start in ir.operations_on(d.id, ActionType.TURN_ON):
                sources = [ir.condition(c) for alt in ir.device_trigger(start) for c in alt]
                if any(needs_new_event(c, stop) for c in sources):
                    continue
                if any(same_trigger(ir, stop, o) for c in sources for o in stops(c.source)):
                    continue  # the same event also stops what started it
                names = " and ".join(dict.fromkeys(c.source for c in sources))
                state = "off" if sources and sources[0].state == SignalState.OFF else "on"
                counts = " and ".join(str(c.preset) for c in ir.counters_of(start))
                because = (f"if the count of {counts} is still reached" if counts else
                           f"if {names} is still {state}" if names else "because nothing else holds it off")
                report.warn(
                    f"{d.id} will start again by itself once '{describe_trigger(ir, stop.trigger)}' is no longer "
                    f"true, {because}.",
                    "If it must stay off, add a start button or say what may restart it.")


def _check_starts_at_power_up(ir: ProgramIR, report: IRReport) -> None:
    """"Start Motor 2 only if S1 is not active" names no start. S1 is off already when the PLC starts, so Motor 2 does not wait for the
    start button of the other outputs. That may be meant, for example for a lamp, so it is reported and not changed. Without a start
    button it is reported if S1 is only named as a permission: "Start Motor 2 when S1 is not active" does say what starts it."""
    def starts(device: str) -> list[list[Condition]]:
        return [[ir.condition(c) for c in a] for o in ir.operations_on(device, ActionType.TURN_ON) for a in ir.device_trigger(o)]

    def only_permitted(device: str) -> bool:
        return any(o.required for o in ir.operations_on(device, ActionType.TURN_ON))

    outputs = [d.id for d in ir.devices if d.role == DeviceRole.OUTPUT and d.id not in report.withheld]
    buttons = list(dict.fromkeys(c.source for d in outputs for a in starts(d) for c in a if kind_of(c.source) == "START_BUTTON"))
    for device in [d for d in outputs if d not in report.sequences.managed and (buttons or only_permitted(d))]:
        for alternative in starts(device):
            if alternative and all(c.state == SignalState.OFF and not c.edge and ir.device(c.source)
                                   and ir.device(c.source).role == DeviceRole.INPUT for c in alternative):
                names = " and ".join(dict.fromkeys(c.source for c in alternative))
                own = [c.source for o in ir.operations_on(device, ActionType.TURN_ON) for a in ir.device_trigger(o) for c in map(ir.condition, a)
                       if c.source in buttons and alternative not in [list(map(ir.condition, x)) for x in ir.device_trigger(o)]]
                if own:  # said in another instruction. "When Start is pressed or S1 is off" is one choice, and it is clear.
                    report.withhold(device, f"it is started with {own[0]}, but it would also run without it as soon as the PLC starts, because of "
                                            f"'{names} off'.", f"If that is only needed while it runs, say 'it must only run while {names} {'are' if ' and ' in names else 'is'} off'.")
                elif buttons:
                    report.warn(
                        f"{device} does not wait for {' or '.join(buttons)}: it starts because {names} is off, and that is already so when "
                        "the PLC starts.",
                        f"If {device} belongs to a sequence, say what it follows, for example 'After Motor 1 starts, start ... only if ...'.")
                else:
                    report.warn(
                        f"Nothing says what starts {device}: it only needs {names} to be off, and that is already so when the PLC starts.",
                        "If something has to start it, say what, for example 'When Start is pressed, start ... only if ...'.")
                break


def _check_logic(ir: ProgramIR, report: IRReport) -> None:
    """Generate the equations and withhold every output whose equations fail a check, until all that is left passes."""
    while True:
        equations = build_equations(ir, report.withheld, report.sequences.plans, report.retained)
        logic = check_equations(ir, equations, report.sequences.plans)
        memory = check_memory(ir, equations, report.sequences.plans) if not logic.failures else logic
        for device, (reason, suggestion) in memory.failures.items():
            report.withhold(device, reason, suggestion)
        if not memory.failures:
            if report.power_up == PowerUp.FIRST_SCAN:
                equations = clear_in_first_scan(equations)
            stale = check_first_scan(equations) if report.power_up == PowerUp.FIRST_SCAN else {}
            flashing = add_flashing(ir, equations)
            faults = check_flashing(ir, flashing) if not stale else {}
            if not stale and not faults:
                equations = flashing
                break
            for light, reason in faults.items():
                report.withhold(light, reason, "This is a fault in the ladder generator, not in your instructions.")
            for bit, reason in stale.items():
                for device in outputs_using(bit, equations):
                    report.withhold(device, reason, "This is a fault in the ladder generator, not in your instructions.")
        _withhold_dependents(ir, report)
    report.equations = equations
    for message, suggestion in logic.warnings + memory.warnings:
        report.warn(message, suggestion)
    for device in dict.fromkeys(d for m in ir.memory_rules if m.kind == MemoryRuleKind.NEW_START for d in m.devices):
        own = next((e for e in equations if e.target == device), None)
        wanted = ir.requirements_on(device)
        if wanted and own and own.blocks and not own.held and not any(b.when == Memory(id=lock_bit(device)) for b in own.blocks):
            off = to_text(any_of(trigger_expression(ir, o.trigger) for o in wanted))
            report.warn(f"{device} is off while {off} is true and runs again by itself when that ends, without a new start: what started it goes "
                        "on in the meantime.", f"If it has to wait for a new start then as well, say it as a stop: 'When ..., stop {device}'.")
    for device in restarts_by_itself(equations):
        report.warn(f"{device} can start by itself as soon as power returns, because its state is kept without power.",
                    "Make sure that an unexpected start cannot hurt anybody, and place the variables declared as RETAIN in "
                    "the retentive memory of your PLC.")


def withhold_rungs(ir: ProgramIR, report: IRReport, faults: dict[str, str]) -> None:
    """Take out every output that depends on a wrongly drawn rung, given as output or bit -> reason."""
    every_output = [e.target for e in report.equations if e.role == Role.OUTPUT]
    for target, reason in faults.items():
        for device in outputs_using(target, report.equations) or every_output:
            report.withhold(device, reason if device == target else f"it needs the rung of {target}, but {reason}",
                            "This is a fault in the ladder generator, not in your instructions.")
    _withhold_dependents(ir, report)
    _check_logic(ir, report)


def _withhold_dependents(ir: ProgramIR, report: IRReport) -> None:
    """A rung that waits on a coil nobody drives would never behave as asked."""
    changed = True
    while changed:
        changed = False
        for plan in [p for p in report.sequences.plans if p.implementation == Implementation.STEP_BITS]:
            lost = [d for d in plan.outputs if d in report.withheld]
            for device in [d for d in plan.outputs if lost and d not in report.withheld]:
                report.withhold(device, f"it belongs to a sequence with {lost[0]}, which has no rung.")
                changed = True
        for o in ir.operations:
            if o.target in report.withheld or ir.device(o.target) is None:
                continue
            state = ir.on_state(o.target)
            groups = ir.device_trigger(o) + (state.while_conditions if state else [])
            for c in (ir.condition(cid) for alt in groups for cid in alt):
                if c.source in report.withheld and c.source != o.target:
                    report.withhold(o.target, f"it depends on {c.source}, which has no rung.")
                    changed = True
                    break
