"""Timer and Counter table: every block with its own identity, what drives it, and its whole life cycle.

It decides nothing about the logic. The times and counts come from the IR, the blocks from equations that have already
been checked. This module says for each block what starts it, what sets it back and what an interruption does to it.
No PLC vendor has been chosen, so the blocks behave as IEC 61131-3 defines them.
"""

from __future__ import annotations

from enum import Enum
from typing import Iterable, Literal, Optional

from .boolean_engine import FIRST_SCAN_DONE, BlockKind, Equation, timer_instances
from .boolean_validator import outputs_using
from .expressions import Memory, any_of, negate, signals, to_text
from .ir import CounterType, Rung, TimerType
from .ladder_generator import time_literal
from .program_ir import Counter, GivenAmount, Operation, ProgramIR, Timer, _Strict
from .sequence_engine import Implementation, SequencePlan


class BlockState(str, Enum):
    IDLE = "IDLE"        # nothing has been measured or counted yet
    RUNNING = "RUNNING"
    DONE = "DONE"
    RESET = "RESET"      # held at the beginning by an input


class StateRule(_Strict):
    """In which state the block is, in terms of its own pins after a scan. Exactly one rule of a block is true."""
    state: BlockState
    when: str
    meaning: str


class TimerCounter(_Strict):
    id: str
    address: str
    kind: Literal["TIMER", "COUNTER"]
    type: str
    preset: float             # seconds, or counts
    unit: Literal["s", "counts"]
    literal: str              # the value at PT or PV, such as T#1m30s
    given: list[GivenAmount]  # the time as it was said
    text: str                 # the same in the words of the instruction; for a counter what it counts
    enable: str               # what is connected to IN, CU or CD
    starts: str
    reset: Optional[str]      # what sets it back to its beginning; None: nothing does
    elapsed: str              # where the PLC keeps the elapsed time or the count
    done: str                 # its output
    drives: str               # the coil that follows its output
    outputs: list[str]        # the devices that depend on it
    step: Optional[str]       # the step of a sequence it belongs to
    operations: list[str]
    instructions: list[str]
    states: list[StateRule]
    initial: BlockState = BlockState.IDLE
    interruption: str         # what a stop, a reset or an abort does to it
    power_up: str
    retain: bool


_TIMER_STATES = {
    TimerType.TON: [
        (BlockState.IDLE, "NOT IN", "its input is off; the elapsed time is zero"),
        (BlockState.RUNNING, "IN AND NOT Q", "the time runs, the output is still off"),
        (BlockState.DONE, "Q", "the time is over; the output stays on as long as the input does")],
    TimerType.TOF: [
        (BlockState.IDLE, "NOT IN AND NOT Q AND ET < PT", "its input has not been on yet"),
        (BlockState.RESET, "IN", "the input is on, so the output is on and the elapsed time is held at zero"),
        (BlockState.RUNNING, "NOT IN AND Q", "the input has ended; the output stays on while the time runs"),
        (BlockState.DONE, "NOT IN AND NOT Q AND ET >= PT", "the time is over and the output is off")],
    TimerType.TP: [
        (BlockState.IDLE, "NOT IN AND NOT Q", "it waits for its input to come on"),
        (BlockState.RUNNING, "Q", "the pulse: the output is on for the whole time, whatever the input does"),
        (BlockState.DONE, "IN AND NOT Q", "the pulse is over; the input must go off before the next one")],
}


def _counter_states(counter: Counter, resettable: bool) -> list[StateRule]:
    down = counter.type == CounterType.CTD
    pin, first = ("LD", "PV") if down else ("R", "0")
    free = f"NOT {pin} AND " if resettable else ""
    rules = [(BlockState.IDLE, f"{free}CV = {first}", "nothing has been counted yet"),
             (BlockState.RUNNING, f"{free}CV > 0 AND CV < PV", "it has counted, but not enough"),
             (BlockState.DONE, f"{free}Q", f"the count has {'come down to zero' if down else 'reached the preset'}")]
    if resettable:
        rules.append((BlockState.RESET, pin, f"the count is held at {'the preset' if down else 'zero'}; nothing is counted"))
    return [StateRule(state=s, when=w, meaning=m) for s, w, m in rules]


def timer_table(ir: ProgramIR, equations: list[Equation], sequences: Iterable[SequencePlan], rungs: list[Rung]) -> list[TimerCounter]:
    # A count only begins again with its step if there is a bit for the step, see `Implementation`.
    steps = {block: step.id for p in sequences for step in p.steps
             for block in [*step.timers, *(step.counters if p.implementation == Implementation.STEP_BITS else [])]}
    # What a new start after the last step switches on is the effect of that command, not of a block in the run before it.
    starts = {block: p.bit("START") for p in sequences for block, step in steps.items() if step in [s.id for s in p.steps]}

    def row(e: Equation) -> TimerCounter:
        block = e.timer or e.counter
        outputs = outputs_using(e.target, [x for x in equations if x.target != starts.get(block.id)])
        return (_timer if e.timer else _counter)(ir, equations, e, outputs, steps, rungs)

    return [row(e) for e in equations if e.timer or e.counter]


def _address(rungs: list[Rung], block_id: str) -> str:
    blocks = [b for r in rungs for b in (r.logic.timer, r.logic.counter) if b]
    return next((b.name for b in blocks if b.id == block_id), "")


def _source(ir: ProgramIR, operations: list[Operation], more: Iterable[str] = ()) -> dict:
    used = {*more, *(s for o in operations for s in o.trace.statements)}
    return {"operations": [o.id for o in operations], "instructions": [s.text for s in ir.statements if s.id in used]}


def _asked_timer(ir: ProgramIR, block_id: str) -> Timer:
    devices = [d.id for d in ir.devices]
    return next(t for t in [t for f in ir.flashes for t in (f.on, f.off)] + ir.timers if block_id == t.id or any(block_id in timer_instances(t.id, d) for d in devices))


def _timer(ir: ProgramIR, equations: list[Equation], e: Equation, outputs: list[str], steps: dict[str, str],
           rungs: list[Rung]) -> TimerCounter:
    block, asked = e.timer, _asked_timer(ir, e.timer.id)
    operations = [o for o in ir.operations if asked in (ir.timer_of(o), *ir.lasting_of(o)) and o.target in outputs
                  or o.target == asked.id and o.id in e.operations]
    enable = to_text(e.condition)
    ends = _ends(equations, e)
    starts, reset, interruption = {
        TimerType.TON: (
            f"{enable} becomes true", ends,
            f"It is set back to zero at once by {ends}. It does not pause: the next start measures the whole time again."),
        TimerType.TOF: (
            f"{enable} becomes false", f"{enable} becomes true again",
            _late_stop(equations, e) or "Its time runs to the end. If its input comes back before, the time is set back to zero."),
        TimerType.TP: (
            f"{enable} becomes true", "the end of its own time",
            "No instruction stops the output earlier, so the pulse always has its full length. A signal during the pulse does "
            "not make it longer."),
    }[block.type]
    return TimerCounter(
        id=block.id, address=_address(rungs, block.id), kind="TIMER", type=block.type.value, preset=block.preset, unit="s",
        literal=time_literal(block.preset), given=asked.given, text=asked.text, enable=enable, starts=starts, reset=reset,
        elapsed=f"{block.id}.ET", done=f"{block.id}.Q", drives=e.target, outputs=outputs, step=steps.get(block.id),
        states=[StateRule(state=s, when=w, meaning=m) for s, w, m in _TIMER_STATES[block.type]], interruption=interruption,
        power_up="It begins at zero: the timers of the standard do not keep their time without power.", retain=False,
        **_source(ir, operations))


def _ends(equations: list[Equation], e: Equation) -> str:
    """What ends the input of an on-delay. A stored start ends with whatever clears it."""
    bit = next((x for x in equations if e.start == Memory(id=x.target) and x.held and not e.blocks), None)
    blocks = bit.blocks if bit else ()
    return to_text(any_of(b.when for b in blocks)) if blocks else to_text(negate(e.condition))


def _late_stop(equations: list[Equation], e: Equation) -> str:
    """The output of an off-delay that other stops can end at once, see `boolean_validator.run_on_bit`."""
    device = next((x for x in equations if any(b.kind == BlockKind.TIME for b in x.blocks)
                   and any(s.id == e.timer.id for b in x.blocks for s in signals(b.when))), None)
    if not device:
        return ""
    at_once = to_text(any_of(b.when for b in device.blocks if b.kind != BlockKind.TIME))
    return f"{at_once} switches {device.target} off at once, although the time of the timer itself runs to its end."


def _counter(ir: ProgramIR, equations: list[Equation], e: Equation, outputs: list[str], steps: dict[str, str],
             rungs: list[Rung]) -> TimerCounter:
    block, asked = e.counter, ir.counter(e.counter.id)
    operations = [o for o in ir.operations if asked in ir.counters_of(o) or o.target == asked.id]
    enable, step, kept = to_text(e.condition), steps.get(block.id), block.id in ir.kept_counters
    reset = to_text(block.reset) if block.reset else None
    by_command = [o for o in ir.operations if o.target == asked.id]
    down = block.type == CounterType.CTD
    if step and kept:
        interruption = f"A stop does not change the count, and the next run goes on from there. It is set back by {reset}."
    elif step:
        interruption = "It belongs to its step: a stop, a reset or an abort ends the step, and the next run counts from the beginning."
    elif by_command:
        interruption = f"A stop does not change the count. Only the reset sets it back ({reset})."
    else:
        interruption = "A stop does not change the count, and no instruction sets it back while the PLC runs."
    loaded = "It is loaded with its preset in the first scan." if down else "It begins at zero."
    return TimerCounter(
        id=block.id, address=_address(rungs, block.id), kind="COUNTER", type=block.type.value, preset=block.preset, unit="counts",
        literal=str(block.preset), given=[], text=asked.noun, enable=enable,
        starts=f"each time {enable} becomes true, once per event however long it lasts", reset=reset, elapsed=f"{block.id}.CV",
        done=f"{block.id}.Q", drives=e.target, outputs=outputs, step=step, states=_counter_states(asked, block.reset is not None),
        initial=BlockState.RESET if step and not kept or block.reset and any(s.id == FIRST_SCAN_DONE for s in signals(block.reset)) else BlockState.IDLE,
        interruption=interruption, power_up="The count is kept without power." if e.retain else loaded, retain=e.retain,
        **_source(ir, operations, asked.statements))
