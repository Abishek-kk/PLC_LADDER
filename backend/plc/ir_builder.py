"""Build the semantic IR from enriched instructions."""

from __future__ import annotations

from .binding import Command, Delay, Fact, FactTrigger, bind
from .dictionary import INPUTS, OUTPUTS
from .ir import CounterType, TimerType
from .parser import ParsedInstruction
from .program_ir import (
    ActionType, Condition, ConditionKind, Counter, Device, DeviceRole, Operation, ProgramIR,
    Relationship, Resolution, Sequence, SignalState, State, StateValue, Statement, Timer, Trace,
    Trigger, Unresolved,
)
from .relationship_graph import RelationshipEdge, RelationshipGraph, RelType

# LEVEL_SENSOR is split into these two by the context engine.
_INPUT_TYPES = set(INPUTS) | {"LEVEL_LOW", "LEVEL_HIGH"}
_OUTPUT_TYPES = set(OUTPUTS)
_ENDS_ON = (ActionType.TURN_OFF, ActionType.RESET)


def split_device_id(device_id: str) -> tuple[str, int | None]:
    base, _, suffix = device_id.rpartition("_")
    return (base, int(suffix)) if base and suffix.isdigit() else (device_id, None)


def device_role(device_id: str) -> DeviceRole | None:
    base = split_device_id(device_id)[0]
    if base in _OUTPUT_TYPES:
        return DeviceRole.OUTPUT
    return DeviceRole.INPUT if base in _INPUT_TYPES else None


def build_ir(instructions: list[ParsedInstruction]) -> ProgramIR:
    return _Builder().build(instructions)


class _Builder:
    def __init__(self) -> None:
        self.ir = ProgramIR()
        self.held: dict[str, Trigger] = {}
        self.held_by: dict[str, list[str]] = {}  # device -> statements that ask for the hold
        self.holds: list[tuple] = []
        self.concurrent: list[tuple[str, str]] = []
        self.delays: dict[tuple, str] = {}

    def build(self, instructions: list[ParsedInstruction]) -> ProgramIR:
        explicit_holds: set[str] = set()
        inferred_holds: list[ParsedInstruction] = []
        for inst in instructions:
            ids = self._statements(inst)
            binding = bind(inst, self._implicit(inst))
            usable = [c for c in binding.commands if c.targets or c.noun]
            if inst.is_ambiguous and not usable:
                self._unresolved(inst, ids, inst.ambiguity_reason, [])
                continue

            reported = len(self.ir.unresolved)
            created = [op for c in usable for op in self._operations(c, inst, ids)]
            for problem in binding.problems:
                devices = list(dict.fromkeys(
                    [o.target for o in created if self.ir.device(o.target)]
                    + [d for d in [*(d for h in binding.holds for d in h.targets), *binding.unclaimed]
                       if self._device(d)]))
                self._unresolved(inst, ids, problem, devices)
                for op in created:
                    op.resolution = Resolution.UNRESOLVED
                    op.notes.append(problem)
            if not created and not binding.holds and len(self.ir.unresolved) == reported:
                self._unresolved(inst, ids, "No command for a known device was recognised.", [])
            for hold in binding.holds:
                self.holds.append((hold, created, ids))
                explicit_holds |= set(hold.targets)
            if inst.latching_requested and not binding.holds:
                inferred_holds.append(inst)

        self._apply_holds()
        for inst in inferred_holds:
            targets = [e.canonical for e in inst.outputs]
            if not explicit_holds & set(targets):
                for t in targets:
                    self.held.setdefault(t, [])
                    self.held_by.setdefault(t, []).extend(f"S{order}" for order, _ in inst.sources)
        self._resolve_named_resets()
        self._build_states()
        self._build_relationships()
        self._build_sequences()
        return self.ir

    # -- registries ----------------------------------------------------

    def _statements(self, inst: ParsedInstruction) -> list[str]:
        ids = []
        for order, text in inst.sources or [(inst.execution_order, inst.original)]:
            sid = f"S{order}"
            if not any(s.id == sid for s in self.ir.statements):
                self.ir.statements.append(Statement(id=sid, order=order, text=text))
            ids.append(sid)
        return ids

    def _device(self, device_id: str) -> bool:
        """Register a device already identified upstream; refuse names of unknown type."""
        if self.ir.device(device_id):
            return True
        role = device_role(device_id)
        if role is None:
            return False
        base, instance = split_device_id(device_id)
        self.ir.devices.append(Device(id=device_id, type=base, instance=instance, role=role))
        return True

    def _condition(self, kind: ConditionKind, source: str, state=SignalState.ON,
                   transition: bool = False, text: str = "") -> str:
        for c in self.ir.conditions:
            if (c.kind, c.source, c.state, c.transition) == (kind, source, state, transition):
                return c.id
        cid = f"C{len(self.ir.conditions) + 1}"
        self.ir.conditions.append(Condition(
            id=cid, kind=kind, source=source, state=state, transition=transition, text=text))
        return cid

    def _trigger(self, facts: FactTrigger) -> Trigger:
        trigger: Trigger = []
        for alternative in facts:
            ids = []
            for f in alternative:
                if self._device(f.device):
                    ids.append(self._condition(ConditionKind.DEVICE_STATE, f.device, f.state,
                                               f.transition, f.text))
            if ids and ids not in trigger:
                trigger.append(ids)
        return trigger

    def _unresolved(self, inst: ParsedInstruction, ids: list[str], reason: str, devices: list[str]) -> None:
        stops = any(a.action_type == "STOP" for a in inst.actions) or "reset" in inst.original.lower() \
            or any("STOP" in e.canonical for e in inst.inputs)
        item = Unresolved(statement=ids[0], reason=reason, devices=devices, affects_stop=stops)
        if item not in self.ir.unresolved:
            self.ir.unresolved.append(item)

    # -- operations ----------------------------------------------------

    def _implicit(self, inst: ParsedInstruction) -> list[Fact]:
        """'then ...' / 'after 5 seconds ...' follow on from what the earlier operation left behind."""
        name = inst.depends_on_output
        if not name:
            return []
        if inst.depends_on_contact == "NC":
            return [Fact(name, SignalState.OFF, True, f"{name} stops")]
        earlier = [o for o in self.ir.operations if o.target == name and o.trace.phrase != "until"]
        off = bool(earlier) and earlier[-1].action in _ENDS_ON
        names = [name]
        if earlier:
            # "Start A and B. Then C": C follows both.
            last = earlier[-1]
            names = [o.target for o in self.ir.operations if self.ir.device(o.target)
                     and (o.order, o.action, o.trigger) == (last.order, last.action, last.trigger)
                     and o.trace.phrase == last.trace.phrase]
        return [Fact(n, SignalState.OFF if off else SignalState.ON, text=f"{n} is {'off' if off else 'on'}")
                for n in names]

    def _operations(self, command: Command, inst: ParsedInstruction, ids: list[str]) -> list[Operation]:
        created: list[Operation] = []
        targets = [command.noun.upper()] if command.noun else command.targets
        if command.noun == "sequence":
            targets = list(dict.fromkeys(o.target for o in self.ir.operations if o.action == ActionType.TURN_ON))
            if not targets:
                self._unresolved(inst, ids, "There is no earlier sequence to reset.", [])
            command.notes.append(f"'the sequence' was read as {', '.join(targets)}.")
            command.noun = ""
        for target in targets:
            already_named = self.ir.device(target) is not None
            if not command.noun and not self._device(target):
                self._unresolved(inst, ids, "It refers to devices that have not been named.", [])
                continue
            unknown = [f.device for alt in command.trigger for f in alt if not self._device(f.device)]
            if unknown:
                self._unresolved(inst, ids, f"The condition refers to {', '.join(unknown)}, which is not a known "
                                            "device.", [target] if self.ir.device(target) else [])
            facts = self._without_redundant_self(command, target)
            trigger = self._gated_trigger(command, inst, facts)
            assumed = self._assumption(inst, target, already_named)
            notes = command.notes + ([assumed] if assumed else [])
            twin = next((o for o in self.ir.operations
                         if (o.action, o.target) == (command.action, target)
                         and _signature(self.ir, o) == _trigger_signature(self.ir, trigger)), None)
            if twin:
                twin.trace.statements += [i for i in ids if i not in twin.trace.statements]
                created.append(twin)
                continue
            op = Operation(
                id=f"OP{len(self.ir.operations) + 1}", order=inst.execution_order,
                action=command.action, target=target, trigger=trigger,
                resolution=Resolution.ASSUMED if notes else Resolution.RESOLVED, notes=notes,
                trace=Trace(statements=list(ids), phrase=command.phrase, normalized="", devices=[]))
            self._describe(op)
            self.ir.operations.append(op)
            created.append(op)
        for a, b in zip(created, created[1:]):
            if a.id != b.id:
                self.concurrent.append((a.id, b.id))
        return created

    def _without_redundant_self(self, command: Command, target: str) -> FactTrigger:
        """'... then stop Motor 1 when S': Motor 1 being on adds nothing to its own stop."""
        if command.delay:
            # "turn it off after 5 seconds" with nothing else to count from: from when it came on.
            if command.action == ActionType.TURN_OFF:
                return command.trigger or [[Fact(target, text=f"{target} is on")]]
        reduced = [[f for f in alt if f.device != target] for alt in command.trigger]
        return reduced if all(reduced) else command.trigger

    def _gated_trigger(self, command: Command, inst: ParsedInstruction, facts: FactTrigger) -> Trigger:
        trigger = self._trigger(facts)
        if command.delay:
            timer_id = self._timer(command.delay, trigger)
            return [[self._condition(ConditionKind.TIMER_DONE, timer_id, text=command.delay.text)]]
        if command.counted:
            cid = f"CTR{len(self.ir.counters) + 1}"
            self.ir.counters.append(Counter(id=cid, type=CounterType(inst.counter.counter_type),
                                            preset=inst.counter.preset, counts=trigger))
            command.counted = False
            return [[self._condition(ConditionKind.COUNTER_DONE, cid, text=f"count {inst.counter.preset}")]]
        return trigger

    def _timer(self, delay: Delay, trigger: Trigger) -> str:
        key = (delay.seconds, delay.timer_type, repr(trigger))
        if key not in self.delays:
            self.delays[key] = f"TMR{len(self.ir.timers) + 1}"
            self.ir.timers.append(Timer(id=self.delays[key], type=TimerType(delay.timer_type),
                                        preset=delay.seconds, enabled_by=trigger, text=delay.text))
        return self.delays[key]

    def _assumption(self, inst: ParsedInstruction, target: str, already_named: bool) -> str:
        entity = next((e for e in inst.outputs if e.canonical == target), None)
        if not entity:
            return ""
        base = split_device_id(target)[0].lower().replace("_", " ")
        if "(resolved: both)" in entity.original and not already_named:
            return f"'both' was read as {base} 1 and {base} 2 because no {base} had been named yet."
        group = [e.canonical for e in inst.outputs if "(resolved: both)" in e.original]
        if target in group and len(group) > 2:
            return f"'both' was read as {', '.join(group)} because more than two had been named."
        words = inst.original.lower()
        if f"all {base}" in words and "(resolved: all)" not in entity.original:
            return f"'all {base}s' could not be expanded because no individual {base} has been named."
        return ""

    def _describe(self, op: Operation) -> None:
        sources: list[str] = [op.target] if self.ir.device(op.target) else []
        for alternative in self.ir.device_trigger(op):
            for cid in alternative:
                source = self.ir.condition(cid).source
                if source not in sources:
                    sources.append(source)
        op.trace.devices = sources
        op.trace.normalized = describe_operation(self.ir, op)

    def _resolve_named_resets(self) -> None:
        """Point 'reset the timer' / 'reset the counter' at the timer or counter it means."""
        for op in self.ir.operations:
            if op.target not in ("TIMER", "COUNTER"):
                continue
            pool = self.ir.timers if op.target == "TIMER" else self.ir.counters
            if len(pool) == 1:
                op.target = pool[0].id
            else:
                noun = op.target.lower()
                reason = f"There is no {noun} to reset." if not pool else f"It is unclear which {noun} to reset."
                op.resolution = Resolution.UNRESOLVED
                op.notes.append(reason)
                self.ir.unresolved.append(Unresolved(
                    statement=op.trace.statements[0], reason=reason, affects_stop=True))
            op.trace.normalized = describe_operation(self.ir, op)
        self.ir.operations = [o for o in self.ir.operations if o.target not in ("TIMER", "COUNTER")]

    # -- states --------------------------------------------------------

    def _apply_holds(self) -> None:
        """A hold with a level condition and no other start is itself the command to run."""
        for hold, created, ids in self.holds:
            level = self._trigger(hold.while_trigger)
            for target in hold.targets:
                if not self._device(target):
                    continue
                starts = self.ir.operations_on(target, ActionType.TURN_ON)
                if level and not starts:
                    op = Operation(
                        id=f"OP{len(self.ir.operations) + 1}", action=ActionType.TURN_ON, target=target,
                        order=int(ids[0][1:]), trigger=level,
                        trace=Trace(statements=list(ids), phrase="keep running while", normalized="", devices=[]))
                    self._describe(op)
                    self.ir.operations.append(op)
                    continue
                self.held[target] = self.held.get(target) or level
                self.held_by.setdefault(target, []).extend(ids)
                for op in created:
                    if starts and op.target != target and op.action == ActionType.TURN_ON:
                        self.concurrent.append((starts[-1].id, op.id))

    def _build_states(self) -> None:
        for device in [d for d in self.ir.devices if d.role == DeviceRole.OUTPUT]:
            on = [o.id for o in self.ir.operations_on(device.id, ActionType.TURN_ON)]
            gates = {t.id for o in self.ir.operations_on(device.id, ActionType.TURN_ON)
                     if (t := self.ir.timer_of(o) or self.ir.counter_of(o))}
            off = [o.id for o in self.ir.operations if o.action in _ENDS_ON and o.target in {device.id} | gates]
            if on or device.id in self.held:
                self._state(device.id, StateValue.ON, on, off, device.id in self.held,
                            self.held.get(device.id, []))
            if off:
                self._state(device.id, StateValue.OFF, off, on)

    def _state(self, subject, value, entered, exited, held=False, while_conditions=None) -> None:
        asked_in = [s for o in self.ir.operations if o.id in entered for s in o.trace.statements]
        asked_in += self.held_by.get(subject, []) if held else []
        self.ir.states.append(State(
            id=f"ST{len(self.ir.states) + 1}", subject=subject, value=value, held=held,
            entered_by=entered, exited_by=exited, while_conditions=while_conditions or [],
            statements=list(dict.fromkeys(asked_in))))

    # -- relationships -------------------------------------------------

    def _build_relationships(self) -> None:
        kinds = {ActionType.TURN_ON: RelType.CONDITIONAL, ActionType.TURN_OFF: RelType.TERMINATION,
                 ActionType.RESET: RelType.RESET, ActionType.INHIBIT: RelType.NEGATION}
        for op in self.ir.operations:
            timer = self.ir.timer_of(op)
            delay = timer.preset if timer else None
            for cid in dict.fromkeys(c for alt in self.ir.device_trigger(op) for c in alt):
                cond = self.ir.condition(cid)
                producer = self._producer(cond, op)
                if producer:
                    kind = RelType.TEMPORAL if timer else (
                        RelType.DEPENDENCY if op.action in _ENDS_ON else RelType.SEQUENTIAL)
                    self._relate(kind, producer.id, op.id, delay)
                elif self.ir.device(cond.source).role == DeviceRole.OUTPUT:
                    level = op.trace.phrase.startswith("keep")
                    self._relate(RelType.CONCURRENT if level else RelType.DEPENDENCY, cid, op.id, delay)
                else:
                    self._relate(kinds[op.action], cid, op.id, delay)
        for state in self.ir.states:
            for cid in dict.fromkeys(c for alt in state.while_conditions for c in alt):
                for op_id in state.entered_by:
                    self._relate(RelType.CONCURRENT, cid, op_id)
        for a, b in self.concurrent:
            self._relate(RelType.CONCURRENT, a, b)

    def _producer(self, cond: Condition, op: Operation) -> Operation | None:
        """The operation that puts the condition's device into the required state."""
        candidates = [o for o in self.ir.operations if o.target == cond.source and o is not op
                      and o.action in (ActionType.TURN_ON, *_ENDS_ON)]
        wanted = [o for o in candidates if (o.action in _ENDS_ON) == (cond.state == SignalState.OFF)]
        pool = wanted or candidates
        position = self.ir.operations.index(op)
        earlier = [o for o in pool if self.ir.operations.index(o) < position]
        return (earlier or pool)[-1] if pool else None

    def _relate(self, kind: RelType, source: str, target: str, delay: float | None = None) -> None:
        if any((r.type, r.source, r.target) == (kind, source, target) for r in self.ir.relationships):
            return
        self.ir.relationships.append(Relationship(
            id=f"R{len(self.ir.relationships) + 1}", type=kind, source=source, target=target, delay=delay))

    def _build_sequences(self) -> None:
        order = {o.id: i for i, o in enumerate(self.ir.operations)}
        links = [(r.source, r.target) for r in self.ir.relationships
                 if r.type in (RelType.SEQUENTIAL, RelType.TEMPORAL, RelType.DEPENDENCY)
                 and r.source in order and order[r.source] < order[r.target]]
        group: dict[str, str] = {}
        level: dict[str, int] = {}
        for source, target in sorted(links, key=lambda x: order[x[1]]):
            group.setdefault(source, source)
            level.setdefault(source, 0)
            merged, kept = group.get(target, target), group[source]
            group[target] = kept
            for k, v in group.items():
                if v == merged:
                    group[k] = kept
            level[target] = max(level.get(target, 0), level[source] + 1)
        for a, b in self.concurrent:
            if a in group and b not in group:
                group[b], level[b] = group[a], level[a]
            elif b in group and a not in group:
                group[a], level[a] = group[b], level[b]
        for root in dict.fromkeys(group[o.id] for o in self.ir.operations if o.id in group):
            members = [o.id for o in self.ir.operations if group.get(o.id) == root]
            steps = [[m for m in members if level[m] == n] for n in sorted({level[m] for m in members})]
            sid = f"SEQ{len(self.ir.sequences) + 1}"
            self.ir.sequences.append(Sequence(id=sid, steps=steps))
            self._state(sid, StateValue.RUNNING, steps[0], steps[-1])
            self._state(sid, StateValue.COMPLETED, steps[-1], [])


def _trigger_signature(ir: ProgramIR, trigger: Trigger):
    def leaf(cid: str):
        c = ir.condition(cid)
        if c.kind == ConditionKind.TIMER_DONE:
            t = ir.timer(c.source)
            return ("T", t.type.value, t.preset, _trigger_signature(ir, t.enabled_by))
        if c.kind == ConditionKind.COUNTER_DONE:
            k = ir.counter(c.source)
            return ("K", k.type.value, k.preset, _trigger_signature(ir, k.counts))
        return ("D", c.source, c.state.value)
    return frozenset(frozenset(leaf(c) for c in alt) for alt in trigger)


def _signature(ir: ProgramIR, op: Operation):
    return _trigger_signature(ir, op.trigger)


def same_trigger(ir: ProgramIR, a: Operation, b: Operation) -> bool:
    return _signature(ir, a) == _signature(ir, b)


def describe_trigger(ir: ProgramIR, trigger: Trigger) -> str:
    def leaf(cid: str) -> str:
        c = ir.condition(cid)
        if c.kind == ConditionKind.TIMER_DONE:
            t = ir.timer(c.source)
            enabled = describe_trigger(ir, t.enabled_by)
            return f"{c.source} done ({t.type.value} {t.preset}s" + (f" from {enabled})" if enabled else ")")
        if c.kind == ConditionKind.COUNTER_DONE:
            k = ir.counter(c.source)
            return f"{c.source} done ({k.preset} x {describe_trigger(ir, k.counts)})"
        return f"{c.source} {c.state.value}"
    return " OR ".join(" AND ".join(leaf(c) for c in alt) for alt in trigger)


def describe_operation(ir: ProgramIR, op: Operation) -> str:
    when = describe_trigger(ir, op.trigger)
    return f"{op.action.value} {op.target}" + (f" WHEN {when}" if when else "")


def relationship_graph(ir: ProgramIR) -> RelationshipGraph:
    """Device-level view of the IR relationships, in the format the API already exposes."""
    graph = RelationshipGraph()
    for d in ir.devices:
        graph.add_node(d.id)
    ops = {o.id: o for o in ir.operations}
    for r in ir.relationships:
        op = ops[r.target]
        target = op.target
        if ir.device(target) is None:
            gated = next((o for o in ir.operations if ir.timer_of(o) and ir.timer_of(o).id == target
                          or ir.counter_of(o) and ir.counter_of(o).id == target), None)
            target = gated.target if gated else target
        if r.source in ops:
            source = ops[r.source].target
            state = next((c.state for alt in ir.device_trigger(op) for c in map(ir.condition, alt)
                          if c.source == source), SignalState.ON)
        else:
            cond = ir.condition(r.source)
            source, state = cond.source, cond.state
        blocks = op.action in (*_ENDS_ON, ActionType.INHIBIT)
        graph.add_edge(RelationshipEdge(
            source=source, target=target, rel_type=r.type, timing=r.delay,
            contact_type="NC" if blocks == (state == SignalState.ON) and r.type != RelType.CONCURRENT else "NO",
            description=op.trace.normalized))
    for s in ir.states:
        if s.held and ir.device(s.subject):
            graph.add_edge(RelationshipEdge(
                source=s.subject, target=s.subject, rel_type=RelType.CONCURRENT,
                description=f"Seal-in for {s.subject}"))
    graph.validate()
    return graph
