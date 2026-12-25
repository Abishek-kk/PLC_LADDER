"""Validation engine: checks IR for completeness, conflicts, and safety issues."""

from __future__ import annotations

from .ir import ClarificationIssue, CoilType, LadderProgram, Rung, LogicType
from .ir_builder import split_device_id


def validate(program: LadderProgram) -> list[ClarificationIssue]:
    """Run all validation checks and return issues."""
    issues: list[ClarificationIssue] = []

    if not program.rungs:
        issues.append(ClarificationIssue(
            message="No valid PLC logic could be generated from the provided instructions.",
            severity="error",
            suggestion="Try a clearer instruction like: 'Start the motor when the start button is pressed, stop when the stop button is pressed.'",
        ))
        return issues

    for rung in program.rungs:
        issues.extend(_validate_rung(rung))

    issues.extend(_check_duplicate_outputs(program))
    issues.extend(_check_missing_stop_conditions(program))
    issues.extend(_check_emergency_stop(program))

    return issues


def _validate_rung(rung: Rung) -> list[ClarificationIssue]:
    issues: list[ClarificationIssue] = []

    if not rung.inputs and not all(o.address.startswith("M") for o in rung.outputs):
        issues.append(ClarificationIssue(
            message=f"Rung {rung.number}: No input devices. What triggers this output?",
            severity="warning",
            suggestion="Specify an input device like a push button or sensor.",
        ))

    if not rung.outputs:
        issues.append(ClarificationIssue(
            message=f"Rung {rung.number}: No output devices. What should be controlled?",
            severity="error",
            suggestion="Specify an output device like a motor, pump, or indicator.",
        ))

    if rung.logic.type == LogicType.MOTOR_START_STOP:
        if not rung.logic.start_conditions:
            issues.append(ClarificationIssue(
                message=f"Rung {rung.number}: Motor start/stop circuit has no start condition.",
                severity="warning",
                suggestion="Specify a start button or start condition.",
            ))
        if rung.logic.latching and not rung.logic.stop_conditions:
            issues.append(ClarificationIssue(
                message=f"Rung {rung.number}: Latching circuit has no stop condition.",
                severity="warning",
                suggestion="A stop button is recommended for safe motor control.",
            ))

    if rung.logic.timer:
        if rung.logic.timer.preset is None:
            issues.append(ClarificationIssue(
                message=f"Rung {rung.number}: Timer specified but no duration given.",
                severity="warning",
                suggestion="Specify the timer duration, e.g. '5 seconds'.",
            ))
        elif rung.logic.timer.preset <= 0:
            issues.append(ClarificationIssue(
                message=f"Rung {rung.number}: Timer preset must be greater than zero.",
                severity="error",
                suggestion="Specify a positive timer value.",
            ))

    if rung.logic.counter and rung.logic.counter.preset <= 0:
        issues.append(ClarificationIssue(
            message=f"Rung {rung.number}: Counter preset must be greater than zero.",
            severity="error",
            suggestion="Specify a positive counter preset.",
        ))

    return issues


def _check_duplicate_outputs(program: LadderProgram) -> list[ClarificationIssue]:
    issues: list[ClarificationIssue] = []
    seen: dict[str, int] = {}

    for rung in program.rungs:
        for out in rung.outputs:
            if out.coil == CoilType.RESET:
                continue  # the other half of the (S) coil before it
            if out.name in seen:
                issues.append(ClarificationIssue(
                    message=f"Output '{out.name}' is controlled by both rung {seen[out.name]} and rung {rung.number}. This may cause conflicts.",
                    severity="warning",
                    suggestion="Ensure only one rung controls each output, or use interlocking logic.",
                ))
            else:
                seen[out.name] = rung.number

    return issues


def _check_missing_stop_conditions(program: LadderProgram) -> list[ClarificationIssue]:
    issues: list[ClarificationIssue] = []

    for rung in program.rungs:
        if rung.logic.latching and not rung.logic.stop_conditions:
            for out in rung.outputs:
                if out.address.startswith("M") or out.coil == CoilType.RESET:
                    continue
                issues.append(ClarificationIssue(
                    message=f"Output '{out.name}' has a latching circuit but no explicit stop condition.",
                    severity="warning",
                    suggestion="Add a stop button or stop condition for safe operation.",
                ))

    return issues


def _check_emergency_stop(program: LadderProgram) -> list[ClarificationIssue]:
    has_motor = any(
        any(split_device_id(o.name)[0] in ("MOTOR", "PUMP", "CONVEYOR", "FAN") for o in r.outputs)
        for r in program.rungs
    )
    has_estop = any(
        any(i.name == "EMERGENCY_STOP" for i in r.inputs)
        for r in program.rungs
    )

    issues: list[ClarificationIssue] = []
    if has_motor and not has_estop:
        issues.append(ClarificationIssue(
            message="Motor/pump/conveyor detected but no emergency stop circuit. Safety-critical applications require a hardware emergency stop — this generated logic does not replace safety-rated hardware.",
            severity="warning",
            suggestion="Consider adding an emergency stop input. Note: real safety functions must use dedicated safety hardware.",
        ))

    return issues
