"""Build the semantic IR from enriched instructions."""

from __future__ import annotations

import re

from .binding import Command, Delay, Fact, FactTrigger, bind
from .dictionary import ABORT_INPUTS, INPUTS, MOMENTARY_PATTERNS, OUTPUTS
from .expressions import paths, to_text
from .ir import CounterType, TimerType
from .memory_grammar import is_retentive, read_rule
from .parser import ParsedInstruction, named_outputs
from .program_ir import (
    ActionType, Condition, ConditionKind, ControlKind, Counter, Device, DeviceRole, MemoryRule, MemoryRuleKind, Operation,
    ProgramIR, Relationship, Resolution, Sequence, SequenceControl, SignalState, State, StateValue, Statement, Timer, Trace,
    Trigger, Unresolved, trigger_expression,
)
from .relationship_graph import RelationshipEdge, RelationshipGraph, RelType

# LEVEL_SENSOR is split into these two by the context engine.
_INPUT_TYPES = set(INPUTS) | {"LEVEL_LOW", "LEVEL_HIGH"}
_OUTPUT_TYPES = set(OUTPUTS)
_ENDS_ON = (ActionType.TURN_OFF, ActionType.RESET)

# Targets that stand for something only known once every instruction has been read.
_PLACEHOLDERS = ("TIMER", "TIMERS", "COUNTER", "SEQUENCE", "LATCH")

_ONCE = re.compile(
    r"\b(?:only|just)\s+once\b|\bonce\s+only\b|\b(?:one|single)\s+cycle\b|\bnot\s+(?:be\s+)?repeat(?:ed)?\b")
_REPEAT = re.compile(
    r"\brepeat(?:s|ed|ing)?\b(?!\s+(?:\w+\s+){0,3}(?:\d+|two|three|four|five|six|seven|eight|nine|ten)\s+times)"
    r"|\bfor\s+(?:each|every|the\s+next)\s+(?:product|part|object|item|piece|cycle)\b"
    r"|\bkeep\s+(?:alternating|repeating|cycling)\b"
    r"|\bwait\s+for\s+the\s+next\b|\bcontinuous\s+cycle\b|\bcycle\s+continuously\b")
_LAMP_COLOUR = re.compile(
    r"\b(red|green|yellow|amber|orange|blue|white)\s+(?:(?:indicator|signal|pilot|warning)\s+)?(?:light|lamp|led|indicator)\b(?!\s*\d)")
# An instruction that continues the one before it: "then ...", "after 5 seconds, ...".
_NEXT_STEP = re.compile(r"\s*(?:and\s+)?(?:then|next|after\s+(?:that|this)|afterwards?|finally|lastly"
                        r"|(?:after|for|wait)\s+(?:another\s+)?[\d.]+\s*(?:s|m|h|seconds?|minutes?|hours?|ms|milliseconds?))\b", re.I)
_ACTIVITY = re.compile(r"\b([a-z]+ing)\s+$")
# "press Start once": one press is enough, so what it starts has to be remembered.
_ONE_PRESS = re.compile(
    r"\b(?:press|push|hit|click)(?:es|ed|ing)?\b(?:\s+(?!and\b|or\b|when\b|if\b)[\w-]+){0,4}?\s+(?:only\s+|just\s+)?once\b"
    r"(?!\s+(?:the|it|motor|sensor)\b)"
    r"|\b(?:one|single|short|brief|momentary)\s+(?:press|push|click)\b|\b(?:press|push)(?:ed)?\s+(?:and\s+releas|briefly|momentarily)")
_NO_LATCH = re.compile(r"\s*(?:do\s+not|never)\s+(?:latch|seal)\b")
# "while Start is pressed", "jog": the output follows the signal, whatever else is said.
_ONLY_AS_LONG = re.compile(
    "|".join(MOMENTARY_PATTERNS) + r"|\b(?:while|as\s+long\s+as)\b|\bpress(?:ing|ed)?\s+and\s+hold|\bhold(?:ing)?\s+(?:down\s+)?(?:the\s+)?"
    r"(?:start|push|jog|run)\b|\bjog")


def split_device_id(device_id: str) -> tuple[str, int | None]:
    base, _, suffix = device_id.rpartition("_")
    return (base, int(suffix)) if base and suffix.isdigit() else (device_id, None)


def device_role(device_id: str) -> DeviceRole | None:
    base = split_device_id(device_id)[0]
    if base in _OUTPUT_TYPES:
        return DeviceRole.OUTPUT
    return DeviceRole.INPUT if base in _INPUT_TYPES else None


def is_abort(ir: ProgramIR, op: Operation) -> bool:
    """A stop caused by a stop button or a protective device, which can happen at any moment."""
    trigger = ir.device_trigger(op)
    return op.action in _ENDS_ON and bool(trigger) and all(
        any(split_device_id(ir.condition(c).source)[0] in ABORT_INPUTS for c in alternative)
        for alternative in trigger)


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
        self.activities: dict[str, str] = {}  # "drilling" -> the device described that way
        self.permissives: dict[str, str] = {}  # operation id -> "run" or "start", see Command.permissive
        self.readings: dict[str, str] = {}  # device -> how an unstated hold was read, see State.reading
        self.not_held: dict[str, list[str]] = {}  # device -> statements that forbid a hold
        self.rules: list[MemoryRule] = []

    def build(self, instructions: list[ParsedInstruction]) -> ProgramIR:
        explicit_holds: set[str] = set()
        inferred_holds: list[ParsedInstruction] = []
        unread = ""  # the previous step, if it could not be read at all
        for inst in instructions:
            ids = self._statements(inst)
            if self._memory_rule(inst, ids):
                continue
            if _NO_LATCH.match(inst.original) and inst.outputs and not inst.inputs:
                for d in named_outputs(inst):
                    self.not_held.setdefault(d.canonical, []).extend(ids)
                continue
            self._learn_activities(inst)
            binding = bind(inst, self._implicit(inst), self.activities)
            controlled = self._controls(inst, binding.commands, ids)
            usable = [c for c in binding.commands if c.targets or c.noun]
            if controlled and not usable and not binding.holds:
                continue
            if inst.is_ambiguous and not usable:
                self._unresolved(inst, ids, inst.ambiguity_reason, [])
                unread = inst.original
                continue

            reported = len(self.ir.unresolved)
            created = [op for c in usable for op in self._operations(c, inst, ids)]
            problems = list(binding.problems)
            if unread and created and _NEXT_STEP.match(inst.original):
                problems.append(f"it comes after '{unread.strip()}', which could not be read.")
            unread = "" if created or binding.holds else inst.original
            for problem in problems:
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
            if inst.latching_requested and not binding.holds and not binding.hold_is_condition:
                inferred_holds.append(inst)

        self._check_lamp_colours()
        self._apply_holds()
        for inst in inferred_holds:
            targets = [e.canonical for e in named_outputs(inst)]
            if not explicit_holds & set(targets):
                for t in targets:
                    if inst.latching_assumed and not self._assume_hold(t):
                        continue
                    self.held.setdefault(t, [])
                    self.held_by.setdefault(t, []).extend(f"S{order}" for order, _ in inst.sources)
        self._resolve_placeholders()
        self._apply_permissives()
        self._hold_after_edges()
        self._read_unstated_holds()
        self._resolve_memory_rules()
        self._build_states()
        self._build_relationships()
        self._build_sequences()
        return self.ir

    def _check_lamp_colours(self) -> None:
        """'the green light' and 'the red light' are two devices, but have one name unless they are numbered."""
        found: dict[str, str] = {}
        for s in self.ir.statements:
            for m in _LAMP_COLOUR.finditer(s.text.lower()):
                found.setdefault(m.group(1), s.id)
        if len(found) > 1 and self.ir.device("INDICATOR_LAMP"):
            self.ir.unresolved.append(Unresolved(
                statement=list(found.values())[1], devices=["INDICATOR_LAMP"],
                reason=f"The {' and the '.join(found)} light cannot be told apart. Call them Lamp 1 and Lamp 2."))

    # -- the process as a whole ----------------------------------------

    def _learn_activities(self, inst: ParsedInstruction) -> None:
        """Remember 'drilling' from 'the drilling motor', and 'pumping' from a pump."""
        text = inst.original.lower()
        for e in inst.outputs:
            word = _ACTIVITY.search(text[:e.span[0]]) if e.span[1] else None
            if word:
                self.activities.setdefault(word.group(1), e.canonical)
            stem = split_device_id(e.canonical)[0].lower()
            self.activities.setdefault(f"{stem}ing", e.canonical)

    def _controls(self, inst: ParsedInstruction, commands: list[Command], ids: list[str]) -> bool:
        """Record commands about the sequence itself. Returns whether the sentence contained one."""
        found = []
        for c in [c for c in commands if c.noun == "sequence"]:
            restart = c.phrase.startswith("restart")
            kind = ControlKind.RESTART if restart else (
                ControlKind.RESET if c.phrase.startswith(("reset", "clear")) else ControlKind.CANCEL)
            found.append((kind, self._trigger(c.trigger)))
            if restart:
                commands.remove(c)
        text = inst.original.lower()
        if _ONCE.search(text):
            found.append((ControlKind.ONCE, []))
        elif _REPEAT.search(text):
            found.append((ControlKind.REPEAT, []))
            stops = [e.canonical for e in inst.inputs if split_device_id(e.canonical)[0] in ABORT_INPUTS]
            if stops and re.search(r"\b(?:until|till|unless)\b", text) and not any(c.targets or c.noun for c in commands):
                commands.append(Command(ActionType.TURN_OFF, "until", 0, 0, noun="sequence",
                                        trigger=[[Fact(s)] for s in stops]))
        for kind, trigger in found:
            self.ir.controls.append(SequenceControl(kind=kind, trigger=trigger, statement=ids[0]))
        return bool(found)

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
                   transition: bool = False, text: str = "", edge: str | None = None) -> str:
        for c in self.ir.conditions:
            if (c.kind, c.source, c.state, c.transition, c.edge) == (kind, source, state, transition, edge):
                return c.id
        cid = f"C{len(self.ir.conditions) + 1}"
        self.ir.conditions.append(Condition(
            id=cid, kind=kind, source=source, state=state, transition=transition, edge=edge, text=text))
        return cid

    def _trigger(self, facts: FactTrigger) -> Trigger:
        trigger: Trigger = []
        for alternative in facts:
            ids = []
            for f in alternative:
                if self._device(f.device):
                    ids.append(self._condition(ConditionKind.DEVICE_STATE, f.device, f.state,
                                               f.transition, f.text, f.edge))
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
        earlier = [o for o in self.ir.operations if o.target == name
                   and not (o.trace.phrase == "until" and is_abort(self.ir, o))]
        if earlier and earlier[-1].trace.phrase == "until" and not inst.timer and len(earlier[-1].trigger) == 1:
            # "Run A until S. Then ...": the next step happens at S, together with A stopping.
            event = [self.ir.condition(c) for c in earlier[-1].trigger[0]]
            return [Fact(c.source, c.state, True, c.text) for c in event]
        off = bool(earlier) and earlier[-1].action in _ENDS_ON
        names = [name]
        if earlier:
            # "Start A and B. Then C": C follows both.
            last = earlier[-1]
            names = [o.target for o in self.ir.operations if self.ir.device(o.target)
                     and (o.order, o.action, o.trigger) == (last.order, last.action, last.trigger)
                     and o.trace.phrase == last.trace.phrase]
        return [Fact(n, SignalState.OFF if off else SignalState.ON, True, f"{n} is {'off' if off else 'on'}")
                for n in names]

    def _operations(self, command: Command, inst: ParsedInstruction, ids: list[str]) -> list[Operation]:
        created: list[Operation] = []
        targets = [command.noun.upper()] if command.noun else command.targets
        for target in targets:
            already_named = self.ir.device(target) is not None
            if not command.noun and not self._device(target):
                self._unresolved(inst, ids, "It refers to devices that have not been named.", [])
                continue
            unknown = [f.device for alt in command.trigger for f in alt if not self._device(f.device)]
            if unknown:
                self._unresolved(inst, ids, f"The condition refers to {', '.join(unknown)}, which is not a known "
                                            "device.", [target] if self.ir.device(target) else [])
            for f in [f for alt in command.trigger for f in alt if f.completed]:
                if self._device(f.device) and not self._end_of_run(f.device):
                    self._unresolved(
                        inst, ids, f"Nothing says when '{f.text}': give {f.device} a run time or a sensor.",
                        [target] if self.ir.device(target) else [])
            facts = self._without_redundant_self(command, target)
            trigger = self._gated_trigger(command, inst, facts)
            assumed = self._assumption(inst, target, already_named)
            notes = command.notes + ([assumed] if assumed else [])
            twin = next((o for o in self.ir.operations
                         if (o.action, o.target) == (command.action, target)
                         and _signature(self.ir, o) == trigger_signature(self.ir, trigger)), None)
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
            if command.permissive:
                self.permissives[op.id] = command.permissive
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
        reduced = [[f for f in alt if f.device != target or f.completed] for alt in command.trigger]
        return reduced if all(reduced) else command.trigger

    def _end_of_run(self, device: str) -> Trigger | None:
        """The trigger that ends the device's run: 'keep it running for 5 seconds', 'until Sensor 1 ...'."""
        ends = [o for o in self.ir.operations_on(device, *_ENDS_ON) if not is_abort(self.ir, o)]
        return ends[-1].trigger if ends else None

    def _gated_trigger(self, command: Command, inst: ParsedInstruction, facts: FactTrigger) -> Trigger:
        if len(facts) == 1 and len(facts[0]) == 1 and facts[0][0].completed and not command.delay:
            return self._end_of_run(facts[0][0].device) or self._trigger(facts)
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

    def _apply_permissives(self) -> None:
        """'Motor 1 must only run if S' next to another start command: S is required, but does not start it."""
        def required(o: Operation) -> str:
            return self.permissives.get(o.id, "") if o.trigger else ""

        for op in [o for o in self.ir.operations if required(o)]:
            starts = [o for o in self.ir.operations_on(op.target, ActionType.TURN_ON) if not required(o)]
            conditions = {c for alternative in op.trigger for c in map(self.ir.condition, alternative)
                          if c.kind != ConditionKind.DEVICE_STATE or c.edge} if starts else set()
            if not starts:
                continue
            if conditions:
                self.ir.unresolved.append(Unresolved(
                    statement=op.trace.statements[0], devices=[op.target],
                    reason="A requirement for running must be a state, not an event, a delay or a count."))
                continue
            if required(op) == "start" and not any(self.ir.timer_of(o) or self.ir.counter_of(o) for o in starts):
                for o in starts:
                    o.trigger = [list(dict.fromkeys(a + b)) for a in o.trigger or [[]] for b in op.trigger]
                    o.trace.statements += [s for s in op.trace.statements if s not in o.trace.statements]
                    self._describe(o)
                self.ir.operations.remove(op)
                self.concurrent = [pair for pair in self.concurrent if op.id not in pair]
                continue
            op.action = ActionType.INHIBIT
            unmet = paths(trigger_expression(self.ir, op.trigger), False)
            op.trigger = [[self._condition(ConditionKind.DEVICE_STATE, s.id, SignalState.ON if on else SignalState.OFF)
                           for s, on in path] for path in unmet]
            self._describe(op)

    def _hold_after_edges(self) -> None:
        """An edge lasts one scan. If something is said to stop the device, it must stay on until then."""
        for device in [d.id for d in self.ir.devices if d.role == DeviceRole.OUTPUT and d.id not in self.held]:
            starts = [o for o in self.ir.operations_on(device, ActionType.TURN_ON) if any(
                self.ir.condition(c).edge for alternative in self.ir.device_trigger(o) for c in alternative)]
            if not starts or any(self.ir.timer_of(o) or self.ir.counter_of(o) for o in starts):
                continue
            if self.ir.operations_on(device, *_ENDS_ON):
                self.held[device] = []
                note = f"{device} keeps running after the {starts[0].trace.normalized.split(' WHEN ')[1]} edge until it is stopped."
                starts[0].notes.append(note)
                starts[0].resolution = Resolution.ASSUMED
            else:
                self.ir.unresolved.append(Unresolved(
                    statement=starts[0].trace.statements[0], devices=[device],
                    reason=f"An edge lasts a single PLC scan, and nothing says how long {device} should then stay on. "
                           "Say what stops it or how long it runs."))

    def _read_unstated_holds(self) -> None:
        """Whether an output stores its state although nobody said "keep it running".

        "Set", "reset", "press once" and a separate stop for something a button starts only make sense for a
        stored state. Every other output follows its start condition; if a separate stop makes that doubtful,
        the reading is reported.
        """
        whole_process = {c.statement for c in self.ir.controls}  # "reset the sequence" says nothing about one device
        for device in [d.id for d in self.ir.devices if d.role == DeviceRole.OUTPUT and d.id not in self.held]:
            starts = self.ir.operations_on(device, ActionType.TURN_ON)
            ends = [o for o in self.ir.operations_on(device, *_ENDS_ON) if o.trigger]
            if not starts or any(self.ir.timer_of(o) or self.ir.counter_of(o) or not o.trigger for o in starts) \
                    or any(self.ir.timer_of(o) for o in ends):
                continue
            words = " ".join(s.text.lower() for s in self.ir.statements
                             if any(s.id in o.trace.statements for o in starts))
            started = to_text(trigger_expression(self.ir, [a for o in starts for a in o.trigger]))
            if device in self.not_held or _ONLY_AS_LONG.search(words) or any("JOG" in self.ir.condition(c).source
                                                  for o in starts for a in o.trigger for c in a):
                continue
            pressed = [self._is_pressed(a) for o in starts for a in o.trigger]
            separate = [o for o in ends if not self._is_release(o, starts)]
            if any(re.search(r"\bset", o.trace.phrase) for o in starts) or all(pressed) and _ONE_PRESS.search(words):
                self.held[device] = []
            elif any(o.action == ActionType.RESET and not set(o.trace.statements) & whole_process for o in ends):
                self.held[device] = []
                self.readings[device] = (f"{device} stays on after {started} until it is reset, because only a stored state "
                                         "can be reset.")
            elif any(o.trace.phrase == "until" for o in ends):
                self.held[device] = []
                if not all(pressed):
                    self.readings[device] = (f"{device} keeps running after {started} is no longer true, because it is meant to "
                                             "run until something else stops it.")
            elif separate and all(pressed):
                self.held[device] = []
                buttons = " or ".join(dict.fromkeys(
                    c.source for o in starts for a in o.trigger for c in map(self.ir.condition, a) if "BUTTON" in c.source))
                self.readings[device] = (
                    f"{device} keeps running after {buttons} is released, because a separate command stops it. Say "
                    f"'only while {buttons} is pressed' if it must stop with the button.")
            elif separate and (any(pressed) or not all(is_abort(self.ir, o) for o in separate)):
                stopped = to_text(trigger_expression(self.ir, [a for o in separate for a in o.trigger]))
                self.readings[device] = (
                    f"{device} runs only while {started} is true, and stops at once when {stopped} is true. Say 'keep it "
                    "running' if it must stay on after its start condition has gone.")

    def _is_pressed(self, alternative: list[str]) -> bool:
        return any("BUTTON" in c.source and c.state == SignalState.ON for c in map(self.ir.condition, alternative))

    def _is_release(self, stop: Operation, starts: list[Operation]) -> bool:
        """'Stop it when Start is released' is how a start without memory ends anyway."""
        started_by = set()
        for alternative in [a for o in starts for a in o.trigger]:
            conditions = [self.ir.condition(c) for c in alternative]
            buttons = [c for c in conditions if "BUTTON" in c.source and c.state == SignalState.ON]
            started_by |= {(c.source, c.state) for c in buttons or conditions}
        opposite = {SignalState.ON: SignalState.OFF, SignalState.OFF: SignalState.ON}
        return all(any((c.source, opposite[c.state]) in started_by for c in map(self.ir.condition, a))
                   for a in stop.trigger)

    # -- rules about memory itself -------------------------------------

    def _memory_rule(self, inst: ParsedInstruction, ids: list[str]) -> bool:
        """Record "must not restart after a power failure" and the like. They command nothing by themselves."""
        named = [e.canonical for e in inst.outputs]
        signals = [e.canonical for e in inst.inputs]
        rule = read_rule(inst.original, signals)
        if rule is None:
            if named and is_retentive(inst.original):
                self.rules.append(MemoryRule(kind=MemoryRuleKind.RETAIN, devices=named, statement=ids[0]))
            return False
        if rule.kind:
            self.rules.append(MemoryRule(kind=rule.kind, scope=rule.scope, devices=named, statement=ids[0]))
        else:
            self.ir.unresolved.append(Unresolved(
                statement=ids[0], reason=rule.problem, devices=[d for d in named if self._device(d)],
                affects_stop=rule.overrides_stop or any("STOP" in s for s in signals)))
        return True

    def _resolve_memory_rules(self) -> None:
        for rule in self.rules:
            unknown = [d for d in rule.devices if not self.ir.device(d)]
            if unknown:
                self.ir.unresolved.append(Unresolved(
                    statement=rule.statement, reason=f"No other instruction says what {' and '.join(unknown)} should do."))
            else:
                self.ir.memory_rules.append(rule)

    def _resolve_placeholders(self) -> None:
        """Point 'the timer', 'all timers', 'the counter' and 'the sequence' at what they mean."""
        replaced: dict[str, str] = {}
        resolved: list[Operation] = []
        number = len(self.ir.operations)
        for op in self.ir.operations:
            if op.target not in _PLACEHOLDERS:
                resolved.append(op)
                continue
            targets = self._placeholder_targets(op)
            if not targets:
                noun = op.target.lower()
                known = {"TIMER": self.ir.timers, "COUNTER": self.ir.counters, "LATCH": self.ir.operations}.get(op.target)
                reason = f"It is unclear which {noun} to reset." if known else f"There is no {noun} to stop or reset."
                self.ir.unresolved.append(Unresolved(
                    statement=op.trace.statements[0], reason=reason, affects_stop=True))
            for i, target in enumerate(targets):
                copy = op.model_copy(deep=True, update={"target": target})
                if i:
                    number += 1
                    copy.id = f"OP{number}"
                self._describe(copy)
                resolved.append(copy)
                replaced.setdefault(op.id, copy.id)
        kept = {o.id for o in resolved}
        self.concurrent = [(replaced.get(a, a), replaced.get(b, b)) for a, b in self.concurrent]
        self.concurrent = [(a, b) for a, b in self.concurrent if {a, b} <= kept]
        self.ir.operations = resolved

    def _placeholder_targets(self, op: Operation) -> list[str]:
        if op.target == "SEQUENCE":
            started = dict.fromkeys(o.target for o in self.ir.operations if o.action == ActionType.TURN_ON)
            stopped = {o.target for o in self.ir.operations
                       if o.action in _ENDS_ON and _signature(self.ir, o) == _signature(self.ir, op)}
            return [d for d in started if d not in stopped] or [d for d in started][:1]
        if op.target == "TIMERS":
            return [t.id for t in self.ir.timers]
        if op.target == "LATCH":
            started = list(dict.fromkeys(o.target for o in self.ir.operations if o.action == ActionType.TURN_ON))
            return started if len(started) == 1 else []
        pool = self.ir.timers if op.target == "TIMER" else self.ir.counters
        return [pool[0].id] if len(pool) == 1 else []

    # -- states --------------------------------------------------------

    def _apply_holds(self) -> None:
        """A hold with a level condition and no other start is itself the command to run."""
        for hold, created, ids in self.holds:
            level = self._trigger(hold.while_trigger)
            # "keep it running after releasing Start", with no other start command: Start is what starts it.
            pressed = [] if level else self._trigger([[Fact(d)] for d in hold.released])
            for target in hold.targets:
                if not self._device(target):
                    continue
                starts = self.ir.operations_on(target, ActionType.TURN_ON)
                if (level or pressed) and not starts:
                    op = Operation(
                        id=f"OP{len(self.ir.operations) + 1}", action=ActionType.TURN_ON, target=target,
                        order=int(ids[0][1:]), trigger=level or pressed,
                        trace=Trace(statements=list(ids), phrase="keep running while" if level else "keep running",
                                    normalized="", devices=[]))
                    self._describe(op)
                    self.ir.operations.append(op)
                    if level:
                        continue
                self.held[target] = self.held.get(target) or level
                self.held_by.setdefault(target, []).extend(ids)
                for op in created:
                    if starts and op.target != target and op.action == ActionType.TURN_ON:
                        self.concurrent.append((starts[-1].id, op.id))

    def _assume_hold(self, device: str) -> bool:
        """'Stop both motors when Stop is pressed' suggests that a press started them and they kept running.

        A sensor that starts the device already says how long it runs, so nothing is assumed then.
        """
        starts = self.ir.operations_on(device, ActionType.TURN_ON)
        sources = {c.source for o in starts for a in self.ir.device_trigger(o) for c in map(self.ir.condition, a)}
        if starts and sources and not any(
                "BUTTON" in s or self.ir.device(s).role == DeviceRole.OUTPUT for s in sources):
            return False
        for o in starts if any("BUTTON" in s for s in sources) else []:
            o.notes.append(f"{device} keeps running after {' and '.join(sorted(sources))} until it is stopped.")
            if o.resolution == Resolution.RESOLVED:
                o.resolution = Resolution.ASSUMED
        return True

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
        asked_in += self.held_by.get(subject, []) if held else self.not_held.get(subject, [])
        self.ir.states.append(State(
            id=f"ST{len(self.ir.states) + 1}", subject=subject, value=value, held=held,
            entered_by=entered, exited_by=exited, while_conditions=while_conditions or [],
            reading=self.readings.get(subject, "") if value == StateValue.ON else "",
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


def trigger_signature(ir: ProgramIR, trigger: Trigger):
    def leaf(cid: str):
        c = ir.condition(cid)
        if c.kind == ConditionKind.TIMER_DONE:
            t = ir.timer(c.source)
            return ("T", t.type.value, t.preset, trigger_signature(ir, t.enabled_by))
        if c.kind == ConditionKind.COUNTER_DONE:
            k = ir.counter(c.source)
            return ("K", k.type.value, k.preset, trigger_signature(ir, k.counts))
        return ("D", c.source, c.edge or c.state.value)
    return frozenset(frozenset(leaf(c) for c in alt) for alt in trigger)


def _signature(ir: ProgramIR, op: Operation):
    return trigger_signature(ir, op.trigger)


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
        return f"{c.source} {c.edge or c.state.value}"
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
