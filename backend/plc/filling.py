"""What fills something must not run while the sensor that stops it says 'full'.

In a repeating cycle a step waits for a new signal: the last bottle can still stand at the sensor, and only the conveyor takes it away, so the conveyor
has to run although the sensor is on. A valve cannot clear its sensor like that. It would open into a full tank, and with a sensor that is stuck it
would never close again. So a valve, a pump and a heater stay off for as long as their sensor is on, and so does everything that a level, a
temperature or a pressure stops. The sequence waits for them in its step. The engine and the checks both take the meaning from here.
"""

from __future__ import annotations

from dataclasses import dataclass

from .expressions import Device, Edge, Expression, all_of, any_of, as_states, negate, signals
from .names import LAMP, kind_of
from .program_ir import ActionType, ConditionKind, DeviceRole, Operation, ProgramIR, Trigger, trigger_expression

_FILLS = {"SOLENOID", "PUMP", "HEATER"}
_MEASURES = {"LEVEL_SENSOR", "LEVEL_HIGH", "LEVEL_LOW", "TEMPERATURE_SENSOR", "PRESSURE_SENSOR"}
_SAYS_FULL = {"LEVEL", "FULL", "OVERFLOW"}  # "the full sensor"
_SHOWS = {LAMP, "ALARM"}                    # fills nothing, whatever ends it


@dataclass(frozen=True)
class Guard:
    """When one output has to stay off in one step."""
    trigger: Trigger            # what says 'full', as alternatives
    full: Expression            # the same as a state: "changes from off to on" is over at once, but the tank stays full
    may_finish: bool = False    # "wait 2 seconds, then close": it may go on when the signal comes, but not begin while the signal is there

    def holds(self, device: str, used: Expression | None) -> Expression:
        """When the output has to be off. `device` stands for its state one scan ago, `used` for a signal that has ended this step before."""
        began = [negate(Device(id=device)), *([used] if used else [])]
        return all_of([self.full, any_of(began)]) if self.may_finish else self.full


def guards(ir: ProgramIR, plan) -> dict[tuple[str, str], Guard]:
    """(step, output) -> what keeps the output off in this step, although the step is active."""
    found = {}
    for step in plan.steps:
        for device in step.active_outputs:
            if guard := _guard(ir, _run(ir, plan, step, device), _whole_run(ir, plan, step, device), device):
                found[step.id, device] = guard
    return found


def stop_signal(ir: ProgramIR, op: Operation) -> Expression:
    """When a stop of an output with logic of its own applies: at a change, but for what fills as long as the sensor says 'full'."""
    trigger = ir.signal_trigger(op)
    when = trigger_expression(ir, trigger)
    if op.action == ActionType.TURN_OFF and any(isinstance(s, Edge) for s in signals(when)) and _full(ir, op.target, trigger) == trigger:
        return as_states(when)
    return when


def check_filling(ir: ProgramIR, plans, report) -> None:
    """Tell the user what the guards do where it is not simply what was said."""
    for plan in plans:
        guarded = guards(ir, plan)
        for step in plan.steps:
            waits = [t for t in step.transitions if t.needs_new_signal]
            for device in step.active_outputs if waits else []:
                guard = guarded.get((step.id, device))
                names = _names(ir, guard.trigger if guard else waits[0].trigger)
                if guard:
                    against = " A valve, a pump or a heater must not start against the sensor that stops it." if kind_of(device) in _FILLS else ""
                    report.warn(
                        f"Assumption: when the cycle begins again and {names} is still {_state(ir, guard.trigger)}, {device} stays off and the sequence waits "
                        f"in step {step.number} until the signal has ended.{against}", f"If it waits there for long, check whether {names} is stuck. A stop and a new start begin the sequence again at step 1.")
                elif kind_of(device) == "MOTOR" and _by_sensor(ir, waits[0].trigger) == waits[0].trigger and not any(
                        kind_of(d) == "CONVEYOR" or (step.id, d) in guarded for d in step.active_outputs) \
                        and device not in plan.step(waits[0].to).active_outputs:
                    report.warn(
                        f"Assumption: when the cycle begins again and {names} is still {_state(ir, waits[0].trigger)}, {device} runs all the same until "
                        "the signal has ended and come again, like a conveyor that has to move the last part away.",
                        f"If {names} says that something is full, call it 'the level sensor'. Then {device} stays off while it is on.")
    for op in ir.operations:
        if op.trigger and stop_signal(ir, op) != trigger_expression(ir, ir.signal_trigger(op)) and not any(op.target in p.outputs for p in plans):
            names = _names(ir, ir.signal_trigger(op))
            report.warn(f"Assumption: {op.target} also stays off while {names} is {_state(ir, ir.signal_trigger(op))} already, and not only from the moment of "
                        "the change. A valve, a pump or a heater must not start against the sensor that stops it.", f"Say 'When {names} is active' to make that clear.")


def _ends(ir: ProgramIR, plan, t, device: str) -> bool:
    """Whether the output is switched off there. The next cycle can switch it on again in the same moment."""
    closed = any(o.target == device and o.action == ActionType.TURN_OFF for o in ir.operations if o.id in t.operations)
    return closed or device not in plan.step(t.to).active_outputs


def _run(ir: ProgramIR, plan, step, device: str) -> list:
    """The steps in which the output stays on from this one until the sequence switches it off, each with its end. Empty if nothing does."""
    found, seen = [], set()
    while step.id not in seen and step.transitions:
        seen.add(step.id)
        found.append((step, step.transitions[0]))
        if _ends(ir, plan, step.transitions[0], device):
            return found
        step = plan.step(step.transitions[0].to)
    return []


def _whole_run(ir: ProgramIR, plan, step, device: str) -> list:
    """The same from the step in which the output comes on."""
    goes_on = {t.to for s in plan.steps if device in s.active_outputs for t in s.transitions if not _ends(ir, plan, t, device)}
    begins = [s for s in plan.steps if device in s.active_outputs and (s is plan.steps[0] or s.id not in goes_on)]
    return next((run for run in (_run(ir, plan, s, device) for s in begins) if any(s is step for s, _ in run)), [])


def _guard(ir: ProgramIR, rest: list, run: list, device: str) -> Guard | None:
    if not rest or not run:
        return None
    end = rest[-1][1]
    if not end.timer:
        full, may_finish = _full(ir, device, end.trigger), False
    elif kind_of(device) not in _FILLS:
        return None  # a fan that runs on for a minute after the temperature is reached must not wait for the heat to end
    else:
        may_finish, enabled_by = True, _full(ir, device, ir.timer(end.timer).enabled_by)
        # "When Sensor 1 is active, wait 2 seconds, then close the valve". Not so if the signal ends something else, or if it opens the valve:
        # "When Sensor 1 detects a bottle, open the valve for 6 seconds".
        its_own = [a for _, t in run[:-1] if not t.timer for a in _full(ir, device, t.trigger)]
        full = [a for a in enabled_by if _sources(ir, a) in [_sources(ir, x) for x in its_own]] if _only_fills(run) else []
        if not full and run[0][1].needs_new_signal and _only_fills(run):
            # "When Sensor 1 is active, start the mixer. After 5 seconds, close the valve": here it would wait open for the signal to end.
            full = _full(ir, device, run[0][1].trigger)
    return Guard(full, as_states(trigger_expression(ir, full)), may_finish) if full else None


def _only_fills(run: list) -> bool:
    """Whether the first signal of the run comes from filling, and is there for nothing else that ends with it."""
    (step, t), following = run[0], run[1][0] if len(run) > 1 else None
    return bool(following) and not t.timer and all(kind_of(d) in _FILLS for d in step.active_outputs) \
        and set(step.active_outputs) <= set(following.active_outputs)


def _full(ir: ProgramIR, device: str, trigger: Trigger) -> Trigger:
    """The alternatives that say 'full' for this output."""
    def measures(source: str) -> bool:
        return kind_of(source) in _MEASURES or bool(_SAYS_FULL & set(source.split("_")))
    kind = kind_of(device)
    return [a for a in _by_sensor(ir, trigger) if kind in _FILLS or kind not in _SHOWS and any(measures(s) for s, _ in _sources(ir, a))]


def _by_sensor(ir: ProgramIR, trigger: Trigger) -> Trigger:
    """The alternatives that only a sensor brings: no output, no count, no time, and not a button alone."""
    kinds = (ConditionKind.DEVICE_STATE, ConditionKind.LASTED)
    return [a for a in trigger if a and all(ir.condition(c).kind in kinds for c in a)
            and all(ir.device(s).role == DeviceRole.INPUT for s, _ in _sources(ir, a)) and any(not kind_of(s).endswith("_BUTTON") for s, _ in _sources(ir, a))]


def _sources(ir: ProgramIR, alternative: list[str]) -> list[tuple]:
    """The inputs behind the conditions with their states, also behind 'has been on for 2 seconds'."""
    behind = [d for c in map(ir.condition, alternative) for d in (
        [ir.condition(i) for a in ir.timer(c.source).enabled_by for i in a] if c.kind == ConditionKind.LASTED else [c])]
    return sorted({(c.source, c.state) for c in behind})


def _names(ir: ProgramIR, trigger: Trigger) -> str:
    return " or ".join(dict.fromkeys(" and ".join(dict.fromkeys(s for s, _ in _sources(ir, a))) for a in trigger))


def _state(ir: ProgramIR, trigger: Trigger) -> str:
    states = {state.value.lower() for a in trigger for _, state in _sources(ir, a)}
    return states.pop() if len(states) == 1 else "active"
