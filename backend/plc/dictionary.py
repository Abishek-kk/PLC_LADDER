"""PLC component keyword dictionaries with synonym support."""

from __future__ import annotations

INPUTS: dict[str, list[str]] = {
    "START_BUTTON": [
        "start button", "start switch", "start push button", "start pb",
        "on button", "run button", "go button",
        "press start", "push start", "pressing start", "pushing start",
        "hit start", "hitting start", "start command", "start signal",
    ],
    "STOP_BUTTON": [
        "stop button", "stop switch", "stop push button", "stop pb",
        "off button", "halt button",
        "press stop", "push stop", "pressing stop", "pushing stop",
        "hit stop", "hitting stop", "stop command", "stop signal",
    ],
    "RESET_BUTTON": [
        "reset button", "reset switch", "reset push button", "reset pb",
        "press reset", "push reset", "pressing reset", "pushing reset",
        "reset is pressed", "reset is pushed", "reset command", "reset signal",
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
        "level transmitter", "tank level", "tank sensor", "tank",
    ],
    "EMERGENCY_STOP": [
        "emergency stop", "e-stop", "estop", "e stop", "emergency button",
        "emergency switch", "emergency shutdown",
    ],
    "SELECTOR_SWITCH": [
        "selector switch", "selector", "mode switch", "hand off auto",
    ],
    "SAFETY_INTERLOCK": [
        "safety interlock", "interlock", "interlock switch",
        "safety gate", "guard switch", "safety relay", "safety sensor",
    ],
    "SAFETY_DOOR": [
        "safety door", "door switch", "guard door", "safety gate switch",
    ],
    "OVERLOAD_RELAY": [
        "overload", "overload relay", "overload condition", "overload contact",
        "thermal overload", "motor overload",
    ],
    "SMOKE_SENSOR": [
        "smoke sensor", "smoke detector",
    ],
    "FLOW_SENSOR": [
        "flow sensor", "flow switch", "flow detector", "flow transmitter",
    ],
    "SENSOR": [
        "sensor",
    ],
    "PRODUCT_SENSOR": [
        "product sensor", "product detection sensor",
        "object sensor", "object detection sensor",
        "part sensor", "part detection sensor",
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
    "CYLINDER": [
        "cylinder", "pneumatic cylinder", "hydraulic cylinder", "air cylinder",
    ],
}

ACTIONS_START: list[str] = [
    "start", "turn on", "turn it on", "activate", "enable", "energize", "run",
    "switch on", "power on", "begin", "engage", "restart", "jog", "operate",
]

ACTIONS_STOP: list[str] = [
    "stop", "turn off", "turn it off", "turn them off",
    "deactivate", "deactivates", "disable", "de-energize",
    "switch off", "power off", "halt", "shut off", "shut down",
    "disengage",
]

# Verbs that only mean "energise" / "de-energise" for one kind of device.
DEVICE_VERBS: dict[str, tuple[list[str], list[str]]] = {
    "SOLENOID": (["open"], ["close", "release"]),
    "CYLINDER": (["extend", "advance", "clamp"], ["retract", "release", "unclamp"]),
    "ALARM": (["sound", "ring"], ["silence", "mute"]),
}

# A stop caused by one of these cancels a sequence; a stop caused by any other input is a step in it.
ABORT_INPUTS: set[str] = {
    "STOP_BUTTON", "EMERGENCY_STOP", "OVERLOAD_RELAY", "SMOKE_SENSOR", "SAFETY_DOOR", "SAFETY_INTERLOCK",
}

# Inputs that are ON when something is wrong, so "healthy" means OFF.
FAULT_INPUTS: set[str] = {"OVERLOAD_RELAY", "EMERGENCY_STOP", "SMOKE_SENSOR"}

LOGIC_KEYWORDS: dict[str, list[str]] = {
    "AND": ["and", "also", "as well as", "together with", "along with", "both"],
    "OR": ["or", "either", "alternatively"],
    "NOT": ["not", "unless", "without", "except when"],
}

CONDITION_KEYWORDS: dict[str, list[str]] = {
    "WHEN": ["when", "whenever", "once", "as soon as", "upon", "detect"],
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

LATCHING_PATTERNS: list[str] = [
    r"\bseal(?:s|ed|ing)?[\s-]?(?:(?:it|them|the\s+\w+|motor\s+\d+)\s+)?in\b",
    r"\bsealed\s+in\b",
    r"\bsealing\b",
    r"\blatch(?:es|ed|ing)?\b",
    r"\bself[\s-]?(?:maintaining|holding)\b",
    r"\bhold(?:ing)?\s+(?:on|in|circuit)\b",
    r"\bhold(?:s|ing)?\s+(?:it|them|itself|themselves)\s+in\b",
    r"\bhold(?:s|ing)?\s+(?:it|them|(?:the\s+)?(?!start|push|button)[a-z]+(?:\s+\d+)?)\s+(?:on|energi[sz]ed|running|open|extended)\b",
    r"\bmaintain(?:ed|ing)?\b.*\b(?:circuit|on|running|active)\b",
    r"\block(?:ed|ing)?\s+in\b",
    r"\b(?:keep|hold|maintain)\s+(?:it|them)\s+(?:going\s+)?(?:until|till)\b",
    r"\bretentive\b",
    r"\bkeep\b.{0,30}\b(?:running|on|active|energized|open|extended|clamped)\b",
    r"\bcontinue\b.{0,30}\b(?:running|to\s+run|on|active)\b",
    r"\bcontinues?\b.{0,30}\b(?:running|to\s+run|on|active)\b",
    r"\bstay\b.{0,30}\b(?:on|running|active)\b",
    r"\bstays?\b.{0,30}\b(?:on|running|active)\b",
    r"\bremain\b.{0,30}\b(?:on|running|active)\b",
    r"\bremains?\b.{0,30}\b(?:on|running|active)\b",
    r"\bafter\s+releasing\b",
    r"\bleav(?:e|es|ing)\b.{0,30}\b(?:running|on|active|energized|open|extended|clamped)\b",
]

MOMENTARY_PATTERNS: list[str] = [
    r"\bonly\s+while\b",
    r"\bonly\s+when\b.{0,20}\bpressed\b",
    r"\bonly\s+as\s+long\s+as\b",
    r"\bwhile\b.{0,20}\b(?:is\s+)?(?:being\s+)?pressed\b",
    r"\bwhile\b.{0,20}\b(?:is\s+)?held\b",
    r"\bonly\s+during\b",
    r"\b(?:not|never|without|no)\s+(?:be\s+|a\s+|any\s+)?(?:keep|stay|remain|continue|latch\w*|seal\w*)\b",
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
