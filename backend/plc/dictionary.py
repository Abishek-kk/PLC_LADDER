"""PLC component keyword dictionaries with synonym support."""

from __future__ import annotations

INPUTS: dict[str, list[str]] = {
    "START_BUTTON": [
        "start button", "start switch", "start push button", "start pb",
        "on button", "run button", "go button",
        "press start", "push start", "pressing start", "pushing start",
        "hit start", "hitting start",
    ],
    "STOP_BUTTON": [
        "stop button", "stop switch", "stop push button", "stop pb",
        "off button", "halt button",
        "press stop", "push stop", "pressing stop", "pushing stop",
        "hit stop", "hitting stop",
    ],
    "PUSH_BUTTON": [
        "push button", "pushbutton", "pb", "momentary button", "momentary switch",
    ],
    "LIMIT_SWITCH": [
        "limit switch", "ls", "position switch", "travel switch",
    ],
    "PROXIMITY_SENSOR": [
        "proximity sensor", "prox sensor", "proximity switch", "prox",
        "proximity detector", "inductive sensor", "capacitive sensor",
    ],
    "TEMPERATURE_SENSOR": [
        "temperature sensor", "temp sensor", "thermocouple", "rtd",
        "temperature switch", "thermal sensor", "thermistor",
    ],
    "PRESSURE_SENSOR": [
        "pressure sensor", "pressure switch", "pressure transmitter",
        "pressure transducer",
    ],
    "LEVEL_SENSOR": [
        "level sensor", "level switch", "float switch", "level detector",
        "level transmitter",
    ],
    "EMERGENCY_STOP": [
        "emergency stop", "e-stop", "estop", "e stop", "emergency button",
        "emergency switch", "emergency shutdown",
    ],
    "SELECTOR_SWITCH": [
        "selector switch", "selector", "mode switch", "hand off auto",
    ],
}

OUTPUTS: dict[str, list[str]] = {
    "MOTOR": [
        "motor", "drive", "electric motor", "ac motor", "dc motor",
    ],
    "PUMP": [
        "pump", "water pump", "hydraulic pump", "feed pump",
    ],
    "CONVEYOR": [
        "conveyor", "conveyor belt", "belt", "conveyor motor",
    ],
    "FAN": [
        "fan", "blower", "exhaust fan", "ventilation fan", "cooling fan",
    ],
    "ALARM": [
        "alarm", "buzzer", "horn", "siren", "audible alarm",
    ],
    "INDICATOR_LAMP": [
        "indicator lamp", "indicator light", "pilot light", "lamp",
        "light", "led", "indicator", "signal light", "warning light",
    ],
    "SOLENOID": [
        "solenoid", "solenoid valve", "valve", "actuator",
    ],
    "HEATER": [
        "heater", "heating element", "heat", "furnace",
    ],
}

ACTIONS_START: list[str] = [
    "start", "turn on", "activate", "enable", "energize", "run",
    "switch on", "power on", "begin", "engage",
]

ACTIONS_STOP: list[str] = [
    "stop", "turn off", "deactivate", "disable", "de-energize",
    "switch off", "power off", "halt", "shut off", "shut down",
    "disengage",
]

LOGIC_KEYWORDS: dict[str, list[str]] = {
    "AND": ["and", "also", "as well as", "together with", "along with", "both"],
    "OR": ["or", "either", "alternatively"],
    "NOT": ["not", "unless", "without", "except when"],
}

CONDITION_KEYWORDS: dict[str, list[str]] = {
    "WHEN": ["when", "whenever", "once", "as soon as", "upon"],
    "IF": ["if", "in case", "provided that", "given that"],
    "AFTER": ["after", "following", "subsequent to", "once"],
    "UNTIL": ["until", "till", "up to", "before"],
    "WHILE": ["while", "during", "as long as"],
    "BUT": ["but", "however", "except", "unless"],
}

TIMER_KEYWORDS: dict[str, list[str]] = {
    "TON": ["delay on", "on delay", "time delay", "wait", "after delay",
            "delay", "ton", "timer on"],
    "TOF": ["delay off", "off delay", "tof", "timer off", "turn off delay"],
    "TP": ["pulse", "one shot", "tp", "pulse timer"],
}

COUNTER_KEYWORDS: dict[str, list[str]] = {
    "CTU": ["count up", "counter", "ctu", "increment", "count"],
    "CTD": ["count down", "ctd", "decrement"],
}

LATCHING_KEYWORDS: list[str] = [
    "seal-in", "seal in", "sealed in", "sealing",
    "latch", "latched", "latching",
    "self-maintaining", "self maintaining",
    "hold on", "holding on", "hold in", "holding circuit",
    "maintain", "maintained", "maintaining circuit",
    "lock in", "locked in", "locking",
    "retentive",
]

CONTACT_TYPE_KEYWORDS: dict[str, list[str]] = {
    "NO": ["normally open", "no contact", "n.o.", "no", "open contact"],
    "NC": ["normally closed", "nc contact", "n.c.", "nc", "closed contact"],
}


def _build_lookup(dictionary: dict[str, list[str]]) -> list[tuple[str, str]]:
    """Build a sorted-by-length-descending list of (synonym, canonical_name)."""
    pairs = []
    for canonical, synonyms in dictionary.items():
        for syn in synonyms:
            pairs.append((syn.lower(), canonical))
    pairs.sort(key=lambda p: len(p[0]), reverse=True)
    return pairs


INPUT_LOOKUP = _build_lookup(INPUTS)
OUTPUT_LOOKUP = _build_lookup(OUTPUTS)
ACTION_START_SORTED = sorted(ACTIONS_START, key=len, reverse=True)
ACTION_STOP_SORTED = sorted(ACTIONS_STOP, key=len, reverse=True)
TIMER_LOOKUP = _build_lookup(TIMER_KEYWORDS)
COUNTER_LOOKUP = _build_lookup(COUNTER_KEYWORDS)
