"""Rung-level models: the ladder generated from the semantic IR in `program_ir.py`."""

from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class ComponentType(str, Enum):
    DIGITAL_INPUT = "DIGITAL_INPUT"
    DIGITAL_OUTPUT = "DIGITAL_OUTPUT"
    ANALOG_INPUT = "ANALOG_INPUT"
    ANALOG_OUTPUT = "ANALOG_OUTPUT"


class ContactType(str, Enum):
    NO = "NO"
    NC = "NC"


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
    contact: ContactType = ContactType.NO
    address: str = ""
    description: str = ""


class TimerConfig(BaseModel):
    type: TimerType = TimerType.TON
    preset: Optional[float] = None
    name: str = "T0"


class CounterConfig(BaseModel):
    type: CounterType = CounterType.CTU
    preset: int = 10
    name: str = "C0"


class LogicBlock(BaseModel):
    type: LogicType
    start_conditions: list[str] = Field(default_factory=list)
    stop_conditions: list[str] = Field(default_factory=list)
    latching: bool = False
    timer: Optional[TimerConfig] = None
    counter: Optional[CounterConfig] = None
    interlock_conditions: list[str] = Field(default_factory=list)


class Rung(BaseModel):
    number: int
    description: str = ""
    inputs: list[PLCComponent] = Field(default_factory=list)
    outputs: list[PLCComponent] = Field(default_factory=list)
    logic: LogicBlock
    branches: list[list[PLCComponent]] = Field(default_factory=list)
    # Branches are parallel to inputs[branch_start:]; earlier contacts stay in series with everything.
    # With no contacts after branch_start, only the branches conduct.
    branch_start: int = 0
    operations: list[str] = Field(default_factory=list)  # semantic IR operations this rung implements


class ClarificationIssue(BaseModel):
    message: str
    severity: str = "warning"  # "warning" | "error"
    suggestion: str = ""


class LadderProgram(BaseModel):
    title: str = "MAIN"
    rungs: list[Rung] = Field(default_factory=list)
    all_inputs: list[PLCComponent] = Field(default_factory=list)
    all_outputs: list[PLCComponent] = Field(default_factory=list)
    issues: list[ClarificationIssue] = Field(default_factory=list)
