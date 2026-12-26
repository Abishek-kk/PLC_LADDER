"""Checks whether a count that something waits for can be reached at all.

A sensor only sees the next product if something brings it there. In 'Press Start to run the conveyor. When Sensor 1 detects a bottle, stop the
conveyor. After 12 bottles, turn on the lamp' every rung does what was said, but nothing runs the conveyor again: the second bottle never comes.
"""

from __future__ import annotations

from dataclasses import dataclass

from .boolean_engine import output_targets
from .boolean_validator import _Asked
from .counting import plural
from .expressions import CounterDone, Device, Edge, Expression, all_of, any_of, literal, negate, satisfying_values, signals, substitute
from .ir_builder import trigger_signature
from .names import kind_of
from .program_ir import (
    ActionType, ConditionKind, Counter, DeviceRole, MemoryRuleKind, ProgramIR, SignalState, Trigger, trigger_expression,
)
from .sequence_engine import Implementation, SequencePlan

_CARRIERS = ("CONVEYOR", "MOTOR")  # what brings the products; a motor only if there is no conveyor
_SEES_PRODUCTS = {"SENSOR", "PRODUCT_SENSOR", "PROXIMITY_SENSOR", "LIMIT_SWITCH"}
_EVENTS = {"", "time", "detection", "activation", "signal", "pulse", "event"}  # counted like this, it need not be a product at all


@dataclass
class _Standstill:
    """What brings the products, but stops for good after so many of them."""
    device: str
    products: int           # 0: it does not run at all while they are counted
    because: str = ""       # the sensors that stop it
    holds: bool = False     # it cannot run either as long as the product is still there
    button: str = ""        # what is said to start it again


def check_counts(ir: ProgramIR, plans: list[SequencePlan], report) -> None:
    outputs = output_targets(ir)
    for counter in [c for c in ir.counters if c.counts and c.preset and c.preset > 0]:
        waiting = [d for d in outputs if any(counter in ir.counters_of(o) for o in ir.operations_on(d))]
        if waiting and set(waiting) <= set(report.withheld):
            continue
        count = _Count(ir, counter, [p for p in plans if p.implementation == Implementation.STEP_BITS])
        if fault := count.reset_fault() or count.event_fault() or count.gate_fault(waiting):
            _refuse(waiting or [counter.id], fault, counter, report)
            continue
        for device in count.cleared_by_its_own():
            report.warn(f"Nothing is counted while {device} is on, because its start sets the count of {counter.preset} back.",
                        "Say 'Reset the count when Reset is pressed' if every product has to be counted.")
        for device in count.off_again():
            report.withhold(device, f"its count goes back to zero in the moment it reaches {counter.preset}, so {device} would be on for one scan only.",
                            "Say how long it should be on, or let something else clear the count, for example Reset.")
        if count.of_products:
            _check_supply(ir, count, waiting, report)


def _refuse(devices: list[str], fault: tuple[str, str], counter: Counter, report) -> None:
    """The reason is told once. The other devices only say that they wait for the same count."""
    report.withhold(devices[0], *fault)
    for device in devices[1:]:
        report.withhold(device, f"it waits for the count of {counter.preset}, which is never reached.")


def _check_supply(ir: ProgramIR, count: _Count, waiting: list[str], report) -> None:
    """Whether what brings the products to the sensor goes on until the count is reached."""
    counter, noun = count.counter, count.noun
    supplies = [{d: count.supply(d) for d in output_targets(ir) if kind_of(d) == kind and count.runs_before_a_product(d)} for kind in _CARRIERS]
    carriers = next(filter(None, supplies), {})
    still = {d: s for d, s in carriers.items() if s and s.products < counter.preset}
    if not still or set(still) & set(report.withheld):
        return
    why = next(iter(still.values()))
    if others := [d for d in carriers if d not in still]:
        if why.products:  # otherwise it is the turn of the others while this is counted
            report.warn(f"{why.device} stops at the first {noun}, and nothing starts it again by itself. The count reaches {counter.preset} only if "
                        f"{' or '.join(others)} brings the {count.nouns} to {count.names}.", f"If {why.device} has to go on, say what starts it again.")
    elif kind_of(why.device) == "MOTOR" and counter.noun in _EVENTS and why.products == 1:
        report.warn(f"{why.because} also stops {why.device}, and nothing starts it again by itself. Its start has to be given again each time until the "
                    f"count of {counter.preset} is reached.", "If it has to go on by itself, say what starts it again.")
    else:
        _refuse(list(dict.fromkeys([why.device, *still, *waiting])), count.explain(why), counter, report)


def _implies(a: Expression, b: Expression) -> bool:
    """Whether `b` is true whenever `a` is. What can never be true implies nothing."""
    return satisfying_values(a) is not None and satisfying_values(all_of([a, negate(b)])) is None


class _Count:
    """One counter, and what each product that it counts does to the rest of the program."""

    def __init__(self, ir: ProgramIR, counter: Counter, plans: list[SequencePlan]):
        self.ir, self.counter = ir, counter
        self.plan_of = {d: p for p in plans for d in p.outputs}
        self.step = next((s for p in plans for s in p.steps if counter.id in s.counters), None)  # it counts from zero in this step, and only there
        self.devices = list(dict.fromkeys(c.source for a in counter.counts for c in map(ir.condition, a) if c.kind == ConditionKind.DEVICE_STATE))
        self.sensors = [d for d in self.devices if ir.device(d).role == DeviceRole.INPUT]
        self.names = " and ".join(self.sensors)
        self.of_products = any(kind_of(d) in _SEES_PRODUCTS for d in self.sensors)
        self.noun = counter.noun if counter.noun not in _EVENTS else "count"
        self.nouns = "products" if self.noun == "count" else plural(self.noun)
        self.signal = self._when(counter.counts)
        same = trigger_signature(ir, counter.counts)
        self.smaller = {c.id: c.preset for c in ir.counters if c is not counter and c.preset and 0 < c.preset < counter.preset
                        and trigger_signature(ir, c.counts) == same}

    def _states(self, e: Expression) -> Expression:
        """Every product brings the edges of its sensor as surely as the states."""
        edges = {s.key: literal(Device(id=s.id), s.direction == "RISING") for s in signals(e) if isinstance(s, Edge) and s.id in self.devices}
        return substitute(e, edges) if edges else e

    def _when(self, trigger: Trigger) -> Expression:
        return self._states(trigger_expression(self.ir, trigger))

    def _comes_with_products(self, when: Expression) -> int | None:
        """Whether every product makes this true, at the sensor or behind it: then 0. If only a smaller count does, that count."""
        for reached in (0, *sorted(self.smaller.values())):
            counts = [literal(CounterDone(id=c), n <= reached) for c, n in self.smaller.items()] + [negate(CounterDone(id=self.counter.id))]
            if any(_implies(all_of([phase, *counts]), when) for phase in (self.signal, negate(self.signal))):
                return reached
        return None

    # -- the count itself ----------------------------------------------

    def reset_fault(self) -> tuple[str, str] | None:
        """'Reset the count when Sensor 1 is not active': then it goes back to zero after every single product."""
        ir, noun = self.ir, self.noun
        resets = [self._when(o.trigger) for o in ir.operations if o.action == ActionType.RESET and o.target == self.counter.id and o.trigger]
        if not resets:
            return None
        # What only comes on with this count is still off.
        starts = {d: ir.operations_on(d, ActionType.TURN_ON) for d in output_targets(ir)}
        off = [negate(Device(id=d)) for d, found in starts.items() if found and all(self.counter in ir.counters_of(o) for o in found)]
        carriers = [d for d in starts if kind_of(d) in _CARRIERS] if self.of_products else []

        def cleared(*facts: Expression) -> bool:
            return _implies(all_of([*facts, *off, negate(CounterDone(id=self.counter.id))]), any_of(resets))

        stopped = [d for d in carriers if cleared(negate(Device(id=d))) and (s := self.stops(d)) and self._comes_with_products(s) == 0]
        if cleared():
            reason = "is held at zero all the time"
        elif cleared(self.signal) or stopped and self.counter.preset > 1:
            reason = f"goes back to zero at every {noun}" + (f", because {self.names} stops {stopped[0]}" if stopped else "")
        elif self.counter.preset > 1 and cleared(negate(self.signal)):
            reason = f"goes back to zero between two {self.nouns}"
        elif carriers and all(cleared(self._running(d)) for d in carriers):
            reason = f"is held at zero while {' or '.join(carriers)} runs"
        else:
            return None
        return f"its count {reason}, so it never reaches {self.counter.preset}.", "Say another moment, for example 'Reset the count when Reset is pressed'."

    def _reset_events(self) -> list[tuple[str, SignalState]]:
        """The outputs whose start or stop is said to set the count back: 'Reset the count when Motor 1 starts'."""
        conditions = [self.ir.condition(c) for o in self.ir.operations if o.action == ActionType.RESET and o.target == self.counter.id
                      for a in o.trigger for c in a]
        return list(dict.fromkeys((c.source, c.state) for c in conditions if c.kind == ConditionKind.DEVICE_STATE and c.transition
                                  and self.ir.device(c.source).role == DeviceRole.OUTPUT))

    def _started_by_it(self, device: str) -> bool:
        starts = self.ir.operations_on(device, ActionType.TURN_ON)
        return bool(starts) and all(self.counter in self.ir.counters_of(o) for o in starts)

    def cleared_by_its_own(self) -> list[str]:
        return [d for d, state in self._reset_events() if state == SignalState.ON and self._started_by_it(d) and d not in self.off_again()]

    def event_fault(self) -> tuple[str, str] | None:
        """A rung can only hold the count at zero for as long as an output is on, or off. What comes in the meantime would be lost, unless
        nothing can come: when the conveyor has stopped, it brings nothing more."""
        ir = self.ir
        found = [[d for d in output_targets(ir) if kind_of(d) == kind and self.runs_before_a_product(d)] for kind in _CARRIERS]
        carriers = next(filter(None, found), []) if self.of_products else []
        for device, state in self._reset_events():
            on = state == SignalState.ON
            if on and self._started_by_it(device) or not on and carriers == [device]:
                continue
            return (f"its count would be held at zero for as long as {device} is {'on' if on else 'off'}, and not only set back when it "
                    f"{'starts' if on else 'stops'}. What is counted in the meantime would be lost.",
                    f"Name the signal that {'starts' if on else 'stops'} {_said(device)}, for example 'Reset the count when Button 1 is pressed'. If the count "
                    f"has to stay at zero for all that time, say 'Reset the count while {_said(device)} is {'running' if on else 'off'}'.")
        return None

    def off_again(self) -> list[str]:
        """'Reset the count when it reaches 10', or when the lamp of the count turns on: the lamp would be off again in the next scan."""
        ir = self.ir
        lit = {o.target for o in ir.operations_of(ActionType.TURN_ON) if self.counter in ir.counters_of(o) and not ir.timer_of(o)}
        by_itself = any(all(c.source in {self.counter.id, *lit} and c.state != SignalState.OFF for c in map(ir.condition, a)) for o in ir.operations
                        if o.target == self.counter.id for a in o.trigger if a)
        return [d for d in output_targets(ir) if by_itself and d in lit and d not in self.plan_of and not ((state := ir.on_state(d)) and state.held)]

    def gate_fault(self, waiting: list[str]) -> tuple[str, str] | None:
        """'Count the boxes with Sensor 1 while the conveyor is running', but every box stops the conveyor in the same moment."""
        ir, order = self.ir, output_targets(self.ir)
        for alternative in self.counter.counts:
            conditions = [ir.condition(c) for c in alternative]
            gates = [c.source for c in conditions if c.source in order and c.state == SignalState.ON]
            sensed = [c.id for c in conditions if c.source not in gates]
            # A counter whose rung stands before the one of the conveyor still sees it running.
            late = [d for d in gates if waiting and min(map(order.index, self.plan_of[d].outputs if d in self.plan_of else [d])) <= min(
                map(order.index, waiting))]
            stopped = next((d for d in late if sensed and self._stops_at_once(d, self._when([sensed]))), None)
            if not stopped or self.step:
                return None
        return (f"{self.names} stops {stopped} at once, so a {self.noun} is never counted while {stopped} is on.",
                f"Leave out 'while {_said(stopped)} is running', or let something else stop {stopped}.")

    def _stops_at_once(self, device: str, sensed: Expression) -> bool:
        if plan := self.plan_of.get(device):
            leaves = [(t, plan.step(t.to)) for s in plan.steps if device in s.active_outputs for t in s.transitions]
            return bool(leaves) and all(not t.timer and device not in after.active_outputs and _implies(sensed, self._when(t.trigger))
                                        for t, after in leaves)
        asked = _Asked.of(self.ir, device)
        ends = [when for _, when in asked.blocks] + ([negate(asked.start)] if asked.start and not (asked.held or asked.stored) else [])
        return bool(ends) and not asked.late and _implies(sensed, self._states(any_of(ends)))

    # -- what brings the products --------------------------------------

    def _running(self, device: str) -> Expression:
        """What is true while the device runs."""
        asked = _Asked.of(self.ir, device) if device not in self.plan_of else None
        follows = asked and asked.start and not (asked.held or asked.stored or asked.late)
        return all_of([Device(id=device), asked.start]) if follows else Device(id=device)

    def stops(self, device: str, by_state: bool = False) -> Expression | None:
        """What stops the device. `by_state`: only what then also keeps it off, not an edge or something that comes later."""
        if plan := self.plan_of.get(device):
            leaves = [t for s in plan.steps if device in s.active_outputs for t in s.transitions
                      if not t.timer and device not in plan.step(t.to).active_outputs]
            found = [trigger_expression(self.ir, t.trigger) for t in leaves]
        else:
            asked = _Asked.of(self.ir, device)
            found = [when for _, when in asked.blocks + asked.needed + ([] if by_state else asked.late)]
        return any_of(found if by_state else map(self._states, found)) if found else None

    def _leader(self, device: str) -> str:
        """'When Motor 1 is running, run the conveyor': what stops Motor 1 for good stops the conveyor as well."""
        seen: list[str] = []
        while device not in [*seen, *self.plan_of]:
            seen.append(device)
            asked = _Asked.of(self.ir, device)
            follows = asked.start if not (asked.held or asked.stored) else None
            device = follows.id if isinstance(follows, Device) and follows.id in output_targets(self.ir) else device
        return device

    def _waits_for_products(self, alternative: list[str]) -> bool:
        return self.counter in self.ir.counters_in([alternative]) or _implies(self._when([alternative]), self.signal)

    def _begins(self, device: str) -> Trigger:
        plan = self.plan_of.get(device)
        return plan.start if plan else [a for o in self.ir.operations_on(device, ActionType.TURN_ON) for a in self.ir.signal_trigger(o)]

    def runs_before_a_product(self, device: str) -> bool:
        """What only a product starts takes it away. It does not bring it."""
        leader = self._leader(device)
        plan, begins = self.plan_of.get(leader), self._begins(leader)
        if begins and all(map(self._waits_for_products, begins)):
            return False
        for step in plan.steps if plan else []:
            if leader in step.active_outputs or step is self.step:
                return leader in step.active_outputs
            if self.step not in plan.steps and any(not t.timer and self._comes_with_products(self._when(t.trigger)) is not None for t in step.transitions):
                return False
        return True

    def supply(self, device: str) -> _Standstill | None:
        """Where the device stops for good, as far as the products decide that. None: it goes on, or something else decides."""
        ir, device = self.ir, self._leader(device)
        plan, pressed = self.plan_of.get(device), [c.source for a in self._begins(device) for c in map(ir.condition, a) if "BUTTON" in c.source]
        by_itself = [a for a in self._begins(device) if not self._waits_for_products(a) and not any("BUTTON" in ir.condition(c).source for c in a)]
        if plan:
            products = self._products_in_steps(device, plan, bool(by_itself) and plan.restart_when_completed)
        else:
            asked, stops = _Asked.of(ir, device), self.stops(device)
            reached = self._comes_with_products(stops) if stops and asked.start else None
            goes_on = reached is None or not reached and (by_itself or not (asked.held or asked.stored))
            products = None if goes_on else reached or 1
        if products is None:
            return None
        stops, state = self.stops(device), self.stops(device, by_state=True)
        holds = bool(state) and self._comes_with_products(state) is not None
        said = {s for o in ir.operations_on(device, ActionType.TURN_ON) for s in o.trace.statements if "BUTTON" in " ".join(o.trace.devices)}
        again = any(r.kind == MemoryRuleKind.NEW_START and device in r.devices for r in ir.memory_rules) or not plan and len(said) > 1
        if again and not holds and products == 1:
            return None  # "It must not restart until Start is pressed again": somebody lets every single product go on
        because = [d for d in self.sensors if stops and any(s.id == d for s in signals(stops))] or self.sensors
        return _Standstill(device, products, " and ".join(because), holds, pressed[-1] if again and pressed else "")

    def _products_in_steps(self, device: str, plan: SequencePlan, begins_again: bool) -> int | None:
        """How many products come before the sequence waits for something that only another product could bring about."""
        if self.step in plan.steps:
            return None if device in self.step.active_outputs else 0
        products, just_seen, visited, step = 0, False, set(), plan.steps[0]
        while step.id not in visited:
            visited.add(step.id)
            runs = device in step.active_outputs
            if not step.transitions:
                return None if runs or begins_again else products
            t = step.transitions[0]
            seen = None if t.timer else self._comes_with_products(self._when(t.trigger))
            if seen is None:
                if runs and not (t.timer and just_seen):
                    return None  # any number of products can come before this step ends
            elif not runs and not _implies(negate(self.signal), self._when(t.trigger)):
                return products  # it could only go on when somebody takes the last product away
            elif runs:
                products, just_seen = products + (seen or 1), True
            step = plan.step(t.to)
            just_seen = just_seen and device in step.active_outputs
        return None

    # -- telling the user ----------------------------------------------

    def explain(self, why: _Standstill) -> tuple[str, str]:
        ir, preset, noun = self.ir, self.counter.preset, self.noun
        device, name, sensor = why.device, _said(why.device), _said(why.because)
        never = f"never reaches {preset}"
        if not why.products:
            return (f"{device} stands still while the {self.nouns} are counted, and nothing else brings them to {self.names}. The count {never}.",
                    f"Say what brings the {self.nouns}, or let {device} run while they are counted.")
        if why.products > 1:
            return (f"{device} stops at a count of {why.products} and nothing starts it again, so the count {never}.",
                    f"Say what starts {device} again, or let it run until the count of {preset}.")
        if why.button and why.holds:
            return (f"{why.because} stops {device} at every {noun} and keeps it off while the {noun} is there, so {why.button} cannot start it again. The "
                    f"count stays at 1 and {never}.",
                    f"If {why.button} has to start it while the {noun} is still there, say 'On the rising edge of {sensor}, stop {name}.'")
        meanwhile = any(o.target != device and o.trigger and _implies(self.signal, self._when(ir.signal_trigger(o)))
                        for o in ir.operations_of(ActionType.TURN_ON))
        return (f"{why.because} stops {device} at every {noun}, and nothing starts it again by itself. The count stays at 1 and {never}.",
                f"Say what starts it again, for example '{'Then' if meanwhile else 'After 2 seconds,'} run {name} again. Repeat the cycle until Stop is "
                "pressed.'" + ("" if meanwhile else f" If something else takes the {noun} away, say 'When {sensor} is not active, run {name} again.'"))


def _said(device: str) -> str:
    """'the conveyor', 'Motor 1'"""
    return device.replace("_", " ").title() if device[-1].isdigit() else f"the {device.replace('_', ' ').lower()}"
