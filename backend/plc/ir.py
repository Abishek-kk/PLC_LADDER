"""Rung-level models: the ladder generated from the semantic IR in `program_ir.py`.

A rung is a network of contacts, in series and in parallel branches nested to any depth, that
drives a coil directly or through a timer or counter block. No PLC vendor has been chosen, so
symbols and blocks are those of the standard: IEC 61131-3, ladder diagram (LD).
"""

from __future__ import annotations

from enum import Enum
from functools import cached_property
from itertools import product
from typing import Annotated, Iterator, Literal, Optional, Union

from pydantic import BaseModel, Field, computed_field

NOTATION = "IEC 61131-3 ladder diagram (LD)"


class ComponentType(str, Enum):
    DIGITAL_INPUT = "DIGITAL_INPUT"
    DIGITAL_OUTPUT = "DIGITAL_OUTPUT"
    ANALOG_INPUT = "ANALOG_INPUT"
    ANALOG_OUTPUT = "ANALOG_OUTPUT"
    MEMORY = "MEMORY"  # an internal bit: it exists in the PLC only and has no terminal


class ContactType(str, Enum):
    NO = "NO"
    NC = "NC"


class CoilType(str, Enum):
    NORMAL = "NORMAL"  # ( ) is on exactly while the rung conducts
    SET = "SET"        # (S) switches on and stays on when the rung opens again
    RESET = "RESET"    # (R) switches off and stays off


class LatchStyle(str, Enum):
    """How an output that has to stay on is held."""
    SEAL_IN = "SEAL_IN"      # by a contact of itself, so it drops out when the PLC stops
    SET_RESET = "SET_RESET"  # by a (S) coil, with an (R) coil on the very next rung


class PowerUp(str, Enum):
    """How stored states get their value when the PLC starts."""
    INITIAL_VALUES = "INITIAL_VALUES"  # from the variable declarations, as IEC 61131-3 defines it
    FIRST_SCAN = "FIRST_SCAN"          # cleared by the ladder itself, for a PLC that may keep its memory without power


class TimerType(str, Enum):
    TON = "TON"
    TOF = "TOF"
    TP = "TP"


class CounterType(str, Enum):
    CTU = "CTU"
    CTD = "CTD"


class LogicType(str, Enum):
    MOTOR_START_STOP = "MOTOR_START_STOP"
    DIRECT_CONTROL = "DIRECT_CONTROL"
    AND_LOGIC = "AND_LOGIC"
    OR_LOGIC = "OR_LOGIC"
    TIMER_CONTROL = "TIMER_CONTROL"
    COUNTER_CONTROL = "COUNTER_CONTROL"
    INTERLOCK = "INTERLOCK"
    SENSOR_CONTROL = "SENSOR_CONTROL"
    LATCH = "LATCH"


class PLCComponent(BaseModel):
    name: str
    type: ComponentType
    address: str = ""
    description: str = ""


# ── What a rung conducts through ──

class Contact(PLCComponent):
    """NO or NC is how this rung reads the device. It says nothing about how a button is wired."""
    kind: Literal["CONTACT"] = "CONTACT"
    contact: ContactType = ContactType.NO


class Series(BaseModel):
    """Conducts when every item does. Without items it is a plain wire."""
    kind: Literal["SERIES"] = "SERIES"
    items: list[Network] = Field(default_factory=list)


class Parallel(BaseModel):
    """Conducts when any branch does. Without branches it never does."""
    kind: Literal["PARALLEL"] = "PARALLEL"
    branches: list[Network] = Field(default_factory=list)


Network = Annotated[Union[Contact, Series, Parallel], Field(discriminator="kind")]
Series.model_rebuild()
Parallel.model_rebuild()


def contacts(network: Network) -> Iterator[Contact]:
    if isinstance(network, Contact):
        yield network
    else:
        for part in network.items if isinstance(network, Series) else network.branches:
            yield from contacts(part)


def _paths(network: Network) -> list[list[Contact]]:
    """Every way through the network, as contacts in series."""
    if isinstance(network, Contact):
        return [[network]]
    if isinstance(network, Parallel):
        return [p for branch in network.branches for p in _paths(branch)]
    return [[c for part in choice for c in part] for choice in product(*map(_paths, network.items))]


# ── What it drives ──

class Coil(PLCComponent):
    coil: CoilType = CoilType.NORMAL


class TimerConfig(BaseModel):
    type: TimerType = TimerType.TON
    preset: Optional[float] = None
    unit: Literal["s"] = "s"
    name: str = "T0"  # address of the block
    id: str = ""      # its name in the equations, e.g. TMR1


class CounterConfig(BaseModel):
    type: CounterType = CounterType.CTU
    preset: int = 10
    name: str = "C0"
    id: str = ""
    reset: Optional[Network] = None  # feeds the input that sets the count back


class LogicBlock(BaseModel):
    type: LogicType
    start_conditions: list[str] = Field(default_factory=list)
    stop_conditions: list[str] = Field(default_factory=list)
    latching: bool = False
    timer: Optional[TimerConfig] = None
    counter: Optional[CounterConfig] = None
    interlock_conditions: list[str] = Field(default_factory=list)


class Instruction(BaseModel):
    """One of the original instructions."""
    id: str
    text: str


class Rung(BaseModel):
    id: str
    number: int
    description: str = ""
    expression: str = ""  # the Boolean logic the rung is drawn from
    network: Network
    outputs: list[Coil]
    logic: LogicBlock
    operations: list[str] = Field(default_factory=list)  # semantic IR operations this rung implements
    instructions: list[Instruction] = Field(default_factory=list)  # the instructions those come from

    @property
    def contacts(self) -> list[Contact]:
        reset = self.logic.counter.reset if self.logic.counter else None
        return [*contacts(self.network), *(contacts(reset) if reset else ())]

    # -- the network for readers that know a single level of branches --
    #
    # It conducts when inputs[:branch_start] conduct and either inputs[branch_start:] or any branch does.
    # With no contacts after branch_start, only the branches conduct.

    @computed_field
    @property
    def inputs(self) -> list[Contact]:
        return self._flat[0]

    @computed_field
    @property
    def branches(self) -> list[list[Contact]]:
        return self._flat[1]

    @computed_field
    @property
    def branch_start(self) -> int:
        return self._flat[2]

    @cached_property
    def _flat(self) -> tuple[list[Contact], list[list[Contact]], int]:
        items = self.network.items if isinstance(self.network, Series) else [self.network]
        own = {o.name for o in self.outputs}

        def seals(item) -> bool:
            return isinstance(item, Contact) and item.name in own

        start = next((i for i, item in enumerate(items) if not isinstance(item, Contact) or seals(item)), len(items))
        first, *others = _paths(Series(items=items[start:]))
        if first and seals(first[0]):  # held, but nothing starts it: the seal-in still counts as a branch
            return items[:start], [first, *others], start
        return items[:start] + first, others, start


class ClarificationIssue(BaseModel):
    message: str
    severity: str = "warning"  # "warning" | "error"
    suggestion: str = ""


class LadderProgram(BaseModel):
    title: str = "MAIN"
    notation: str = NOTATION
    rungs: list[Rung] = Field(default_factory=list)
    all_inputs: list[PLCComponent] = Field(default_factory=list)
    all_outputs: list[PLCComponent] = Field(default_factory=list)
    issues: list[ClarificationIssue] = Field(default_factory=list)
    incomplete: bool = False  # not everything that was said is on the rungs
    withheld: list[str] = Field(default_factory=list)  # the outputs without a rung
