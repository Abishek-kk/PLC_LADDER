"""Tells the devices of one kind apart by their number ('Motor 1'), their name ('the fill valve') and, for lights, their colour.

For the grammar all valves are one kind of device. So a program with several valves is read with a number for each of them, and the
numbers are replaced by the names as soon as the intermediate representation is built. A program that speaks of a single valve
needs nothing of this: it is SOLENOID, whatever it is called.

Here it is also decided which devices 'all the motors' and 'the motor' are. Whatever cannot be told apart ('the motor' beside Motor 1
and Motor 2, 'a light ... another light') is reported. Taking it for one of them would draw a wrong ladder.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

from .dictionary import ACTIONS_START, ACTIONS_STOP, INPUT_LOOKUP, INPUTS, OUTPUT_LOOKUP, OUTPUTS
from .parser import ParsedEntity, button_words, find_entities
from .program_ir import ProgramIR, Unresolved

LAMP = "INDICATOR_LAMP"
_COLOURS = ("red", "green", "yellow", "amber", "orange", "blue", "white")
_LIKE_YELLOW = {"yellow", "amber", "orange"}
_COUNTS = ("two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
_ORDINALS = {w: i for i, w in enumerate("first second third fourth fifth sixth seventh eighth ninth tenth".split(), 1)}
_OTHERS = {"another", "other", "different"}
_ONE_OF_THEM = {"a", "an", "one"}
_ANY = {"any", "no", "either", "neither"}
_OF_SEVERAL = _ANY | {"both", "all", "each", "every"}
_DETERMINERS = {"the", "this", "that", "these", "those", "its", "their", "both", "all", "each", "every", "any", "no", "either", "neither",
                "whichever", *_ONE_OF_THEM, *_OTHERS, *_COUNTS, *_ORDINALS}
# "the start button light" is "the start light", and "the next red light" is the red light. Without a name behind it, "the next motor" is open.
_FILLERS = {"same", "corresponding", "respective", "button", "next", "following", "current", "whole", "entire", "single"}
_WHICH_ONE = {"next", "following", "last", "previous", "remaining", "current", "new"}
# "the running motor" is whichever motor runs, not a motor called "running". For a light or a switch it is a name.
_AS_IT_IS = {"running", "stopped", "active", "inactive", "idle", "failed", "faulty", "standby", "healthy", "started", "tripped"}
_VERBS = {p.split()[0] for p in ACTIONS_START + ACTIONS_STOP} | {"open", "close", "press", "push", "release", "keep", "set", "clear", "put", "make",
                                                                 "show", "flash", "pulse", "sound", "detect", "hold", "leave", "wait", "count"}
_LEVELS = {"full", "empty", "high", "low"}
# No name goes on over one of these words. The words of `_STATES` can be part of a name, but only after "the": "the motor running light".
_ENDS_NAME = {"and", "or", "nor", "but", "then", "also", "when", "whenever", "if", "once", "until", "till", "unless", "while", "after", "before", "as",
              "is", "are", "was", "be", "been", "being", "has", "have", "not", "to", "for", "of", "from", "with", "by", "in", "at", "into", "so", "it",
              "them", "they", "which", "who", "must", "should", "will", "would", "can", "cannot", "may", "shall", "do", "does", "only", "goes", "comes",
              "gets", "becomes", "stays", "remains", "sees", "reaches", "again", "immediately", "now", "up", "down", "out", "long", "soon",
              "second", "seconds", "sec", "secs", "minute", "minutes", "min", "mins", "hour", "hours", "ms", "millisecond", "milliseconds",
              "passing", "entering", "leaving", "reaching", "crossing", "approaching", "using", "near", "above", "below", "under", "over", "behind",
              "latch", "unlatch", "retain", "remember", "store", "allow", "let", "beside", "inside", "outside", "through", "past", "between", "keeping", "leaving", "letting", "making", "having", "getting", "setting",
              *(v + "s" for v in _VERBS), *(v + "es" for v in _VERBS), "energizes", "energises", "closes", "releases", "pulses",
              *(_VERBS - {"start", "stop", "run", "reset", "open", "close", "power", "push"})}
# How or how often something happens. No device and no thing is called so: "the slowly motor", "detects quickly an object".
_NEVER_A_NAME = ("except besides instead sometimes maybe perhaps almost barely twice once thrice halfway backwards forwards about around very too quite "
                 "rather always often seldom somewhat otherwise else yet ever still just even already than like per via inverted negated").split()
NO_NAME = re.compile(rf"(?!(?:supply|assembly|anomaly)\b)[a-z]+ly|{'|'.join(_NEVER_A_NAME)}")
_STATES = {"on", "off", "start", "stop", "run", "reset", "open", "close", "power", "push", "active", "inactive", "running", "stopped", "started",
           "pressed", "released", "detected", "closed", "opened", "activated", "deactivated", "true", "false"}
# Without "the" a name can only begin after one of these words: "stop left pump", "if bottle sensor is active".
_BEFORE_NAME = {"on", "off", "with", "by", "of", "start", "stop", "flash", "activate", "deactivate", "enable", "disable", "energize", "clear", "reset", "set",
                "pulse", "keep"}
_BEFORE_OUTPUT = {"run", "open", "close", "extend", "retract", "sound", "silence", "operate", "restart", "starts", "stops", "runs", "opens", "closes",
                  "starting", "stopping", "running", "opening", "closing"}
_BEFORE_INPUT = {"when", "whenever", "if", "once", "until", "till", "unless", "while", "after", "at", "press", "push", "pressing", "pushing", "release",
                 "releasing", "hold", "holding", "hit", "using", "from", "not", "nor", "than", "as", "before", "prevent", "inhibit", "block", "passed",
                 "past", "with", "by", "of"}
# "the box leaves sensor 1", "the bottle ignores the cap sensor": what a thing does belongs to no name.
THING = (r"(?:products?|parts?|pieces?|items?|objects?|box(?:es)?|bottles?|units?|workpieces?|components?|packages?|cartons?|crates?|pallets?|trays?|cans?|"
         r"jars?|bags?|containers?|vehicles?|cars?|trucks?|tablets?|caps?)")
_THING_DOES = re.compile(rf"\b{THING}\s+(?:(?:has|have)\s+(?:not\s+)?(?:yet\s+)?(?=[a-z])|(?=[a-z]+(?<!s)s\b))")
# "Start left motor 1": with a number, only these words are taken for a name without "the". Any other one may be a word that was misheard.
_USUAL_NAME = set("left right main front rear back upper lower top bottom inner outer middle inlet outlet fill filling drain draining feed infeed outfeed "
                  "discharge supply mixing mixer cooling heating exhaust drilling cutting hydraulic pneumatic vacuum water oil air coolant spare standby "
                  "backup bottle box cap product part level north south east west".split())
# "Stop the left motor and reverse motor": the reverse motor, or an order?
_MAY_BE_ORDER = set("reverse forward jog brake ramp home index kill cut invert toggle change slow speed trip isolate arm move rotate park fire trigger check "
                    "test inspect verify lift lower raise pull reduce increase decrease adjust".split())
# "fault light turns on ..., if fault light is on". Without such a word behind it, the first word may be a command that is not known: "kill lamp 1".
_ABOUT_IT = re.compile(r"(?:\s+\d+)?\s+(?:is|are|turns?|comes?|goes|stays?|remains?|must|should|shall|will|has|starts?|stops?|runs?|opens?|closes?|"
                       r"detects?|senses?|sees?|counts?|trips?|activates?)\b")
# "any of the motors" is not all of them, and in "fill valves" there is a name before the noun, but not in "stop valves".
_SOME_OF = re.compile(r"\b(?:any|none|one|some|either|neither|most|half|rest|\d+)\s+of\s+$")
_BEFORE_ALL = _BEFORE_OUTPUT | _BEFORE_NAME | _BEFORE_INPUT | _VERBS | {"and", "or", "then", "also", "but"}
# "Stop the motors": all of them. To start them all, it has to be said.
_STOPPED = re.compile(r"\b(?:stop|halt|shut|close|(?:turn|switch|power)\w*\s+(?:\w+\s+){0,3}?off)")
_LIGHT_NAME = {*_COLOURS, "fault", "warning", "status", "ready", "alarm", "signal", "pilot", "indicator", "batch", "complete", "error", "trip", "power"}
_DEVICE_WORD = re.compile("|".join(sorted({w.split()[-1] for words in OUTPUTS.values() for w in words} | {"tank", "station", "line", "zone"})))
_COLOUR = rf"(?:{'|'.join(_COLOURS)})"
_LAMP_WORD = r"(?:light|lamp|led|indicator)"
# "the red, yellow and green lights" → "the red light, the yellow light and the green light"
_COLOUR_LIST = re.compile(
    rf"\b(?P<the>(?:the|a|an)\s+)?(?P<first>{_COLOUR}(?:(?:\s*,\s*(?:and\s+|or\s+)?|\s+(?:and|or)\s+)(?:(?:the|a|an)\s+)?{_COLOUR})+)\s+"
    rf"(?P<kind>(?:(?:indicator|signal|pilot|warning)\s+)?{_LAMP_WORD})s?\b")
# Where a device is. That changes nothing, unless it tells two of them apart. "Stop the conveyor at the exit" may be about what is on it.
_WHERE = (r"(?:above|below|over|under|behind|beside|near|inside|outside|at|by|on|in|next\s+to|in\s+front\s+of)\s+the\s+(?:left|right|door|gate|exit|"
          r"entrance|entry|wall|ceiling|roof|panel|control\s+panel|cabinet|room|control\s+room|hall|corridor|office|machine|building|warehouse)"
          r"(?:\s+side)?\b(?!\s+\d)")
PLACE = re.compile(rf"\b(?:lights?|lamps?|leds?|indicators?|alarms?|horns?|sirens?|buzzers?|fans?|pumps?|heaters?|valves?|buttons?|sensors?|switch|"
                   rf"switches)(?:\s+\d+)?\s+(?P<place>{_WHERE})")
_UNIT = re.compile(r"\s*(?:ms|milliseconds?|s|secs?|seconds?|m|mins?|minutes?|h|hrs?|hours?|days?)\b")
_NO_LIGHT = re.compile(r"\blight\s+(?:sensor|curtain|barrier|switch|beam|gate|grid)s?\b")


@dataclass(frozen=True)
class Kind:
    """Devices that the grammar cannot tell apart without a number."""
    device: str                       # as the dictionary calls it
    word: str                         # as it is called in a message
    nouns: tuple[str, ...]            # words for it that say nothing about which one it is
    suffix: str = ""                  # of the id of a named one; empty: `device`
    examples: tuple[str, str] = ("", "")
    states_are_names: bool = False    # "the motor running light", "the open button"
    always_named: bool = False        # "the forward button" is FORWARD_BUTTON even if there is no other one
    unlike: tuple[str, ...] = ()      # words for it that may stand for another device: "the fan ... the blower"
    family: frozenset[str] = frozenset()  # "the button" can also be the start button

    @property
    def is_input(self) -> bool:
        return self.device in INPUTS

    @property
    def is_light(self) -> bool:
        return self.device == LAMP

    @property
    def noun(self) -> str:
        return rf"(?:{'|'.join(sorted(map(re.escape, self.nouns), key=len, reverse=True))})"

    def may_differ(self, a: Name, b: Name, said: set[str]) -> bool:
        """'The fan' and 'the blower' can be one device or two, but 'the fan' and 'the cooling fan' are one. "The tank" is no sensor."""
        return a == Name() and b.name in self.unlike and not said <= {"tank", "heat"}

    @property
    def advice(self) -> str:
        a, b = self.examples
        colour = "a colour, a name" if self.is_light else "a name"
        return f"Give each {self.word} {colour} or a number of its own, for example '{a}' and '{b}'."


def _kind(device: str, word: str, examples: str, nouns: str = "", unlike: str = "", **options) -> Kind:
    """Without `nouns` every word of the dictionary says the same, except for those in `unlike`."""
    a, b = examples.split(", ")
    others = tuple(unlike.split(", ")) if unlike else ()
    return Kind(device, word, tuple(nouns.split(", ")) if nouns else tuple(w for w in (INPUTS | OUTPUTS)[device] if w not in others),
                examples=(f"the {a} {word}", f"the {b} {word}"), unlike=others, **options)


# In this order: "the pump light" is a light and "the pump pressure sensor" is a sensor, so they are read before the pumps.
KINDS = [
    _kind(LAMP, "light", "red, green", "light, lamp, led, indicator", suffix="LIGHT", states_are_names=True),
    _kind("START_BUTTON", "start button", "left, right", unlike="on button, run button, go button"),
    _kind("STOP_BUTTON", "stop button", "left, right", unlike="off button, halt button"),
    _kind("RESET_BUTTON", "reset button", "left, right"),
    _kind("EMERGENCY_STOP", "emergency stop", "left, right"),
    _kind("PUSH_BUTTON", "button", "forward, reverse", suffix="BUTTON", states_are_names=True, always_named=True,
          family=frozenset({"START_BUTTON", "STOP_BUTTON", "RESET_BUTTON", "EMERGENCY_STOP"})),
    _kind("SELECTOR_SWITCH", "selector switch", "left, right", unlike="mode switch, hand off auto"),
    _kind("LIMIT_SWITCH", "limit switch", "left, right", unlike="position switch, travel switch", states_are_names=True),
    _kind("PROXIMITY_SENSOR", "proximity sensor", "left, right", unlike="inductive sensor, capacitive sensor"),
    _kind("TEMPERATURE_SENSOR", "temperature sensor", "tank, motor", unlike="thermocouple, rtd, temperature switch, thermal sensor, thermistor"),
    _kind("PRESSURE_SENSOR", "pressure sensor", "inlet, outlet", unlike="pressure switch, pressure transmitter, pressure transducer"),
    _kind("FLOW_SENSOR", "flow sensor", "inlet, outlet", unlike="flow switch, flow detector, flow transmitter"),
    _kind("SMOKE_SENSOR", "smoke sensor", "left, right"),
    _kind("LEVEL_SENSOR", "level sensor", "high, low", unlike="float switch", states_are_names=True),
    _kind("OVERLOAD_RELAY", "overload", "pump, fan", "overload relay, overload condition, overload contact, thermal overload, overload"),
    _kind("SAFETY_DOOR", "safety door", "left, right", unlike="door switch, safety gate switch"),
    _kind("SAFETY_INTERLOCK", "interlock", "left, right", unlike="safety gate, guard switch, safety relay, safety sensor"),
    _kind("PRODUCT_SENSOR", "sensor", "bottle, cap", "detection sensor, sensor", suffix="SENSOR"),
    _kind("SENSOR", "sensor", "bottle, cap", states_are_names=True, family=frozenset({
        "PROXIMITY_SENSOR", "TEMPERATURE_SENSOR", "PRESSURE_SENSOR", "FLOW_SENSOR", "SMOKE_SENSOR", "LEVEL_SENSOR", "PRODUCT_SENSOR"})),
    _kind("ALARM", "alarm", "level, pressure", "alarm", "buzzer, horn, siren"),
    _kind("CYLINDER", "cylinder", "left, right", "cylinder"),
    _kind("HEATER", "heater", "left, right", unlike="furnace"),
    _kind("SOLENOID", "valve", "fill, drain", unlike="actuator", suffix="VALVE"),
    _kind("MOTOR", "motor", "left, right", "motor", "drive"),
    _kind("PUMP", "pump", "left, right", "pump"),
    _kind("CONVEYOR", "conveyor", "infeed, outfeed"),
    _kind("FAN", "fan", "left, right", "fan", "blower"),
]
LIGHT = KINDS[0]
# What the id of a device with a name ends in: LEFT_PUMP, FILL_VALVE, BLOWER.
_SUFFIXES = {**{k.suffix or k.device: k.device for k in KINDS}, "LEVEL_LOW": "LEVEL_LOW", "LEVEL_HIGH": "LEVEL_HIGH",
             **{w.upper().replace(" ", "_"): k.device for k in KINDS for w in k.unlike}}
_KNOWN = {*INPUTS, *OUTPUTS, "LEVEL_LOW", "LEVEL_HIGH"}


@dataclass(frozen=True)
class Name:
    """What a mention says about its device. Whatever it does not say is empty."""
    colour: str = ""
    name: str = ""
    number: int | None = None

    def id(self, kind: Kind) -> str:
        words = "_".join(re.sub(r"\W+", "_", w).upper() for w in (self.colour, self.name) if w)
        if words and not self.name.endswith(kind.unlike or " "):  # "the horn" is HORN
            words += f"_{kind.suffix or kind.device}"
        return (words or kind.device) + (f"_{self.number}" if self.number is not None else "")

    def leaves_open(self, other: Name) -> bool:
        """Whether this could be the other device, described with fewer words."""
        return self != other and all(a in (b, "", None) for a, b in ((self.colour, other.colour), (self.name, other.name), (self.number, other.number)))


@dataclass
class _Mention:
    sentence: int
    start: int
    end: int
    name: Name
    words: str        # as it is said
    noun: str         # "valve" in "the fill valve"
    determiner: str
    many: bool
    listed: bool      # "the run and fault lights": more devices are named than read
    unread: str       # "run" in "... and run light": the name of a light, or a command?
    referring: str    # "next", "running": says which one it is only together with everything else that is said
    counted: bool     # "the second motor", not "motor 2"
    described: str    # the words before it that belong to its name
    place: str        # "above the door"


@dataclass
class Named:
    """A device that is read with a number, and what it is called."""
    kind: Kind
    id: str
    words: str
    name: str
    nouns: set[str]


@dataclass
class Names:
    """The sentences with a number for every device that has a name, and the way back."""
    sentences: list[str]
    names: dict[int, Named] = field(default_factory=dict)  # by the number
    problems: list[tuple[int, str, Kind | None]] = field(default_factory=list)  # (sentence, what is unclear, about which devices)

    def restore(self, ir: ProgramIR, problems: list[tuple[str, str, Kind | None]], said: dict[str, str]) -> ProgramIR:
        """The program with the names of the devices, and with everything withheld that depends on devices which are not clear.

        `said` holds the sentences as they were before a number took the place of a name.
        """
        found = []
        for statement, reason, kind in problems:
            unclear = [d.id for d in ir.devices if kind and kind_of(d.id) == kind.device]
            affected = {o.target for o in ir.operations if ir.device(o.target) and (o.target in unclear or statement in o.trace.statements)}
            found.append(Unresolved(statement=statement, reason=reason, devices=sorted({*affected, *(unclear if kind and not kind.is_input else [])}),
                                    affects_stop=True))
        ir.unresolved = found + ir.unresolved  # whatever else could not be read there is a result of it
        if self.names:
            ir = ProgramIR.model_validate_json(self.say(ir.model_dump_json()))
        for d in ir.devices:
            if d.instance in self.names:
                base, _, number = d.id.rpartition("_")
                d.type, d.instance = (base, int(number)) if number.isdigit() else (d.id, None)
        for s in ir.statements:
            s.text = said.get(s.id, s.text)
        return ir

    def say(self, text: str) -> str:
        """The text with the names instead of the numbers."""
        for number, x in self.names.items():
            for state in ("LEVEL_LOW", "LEVEL_HIGH") if x.kind.device == "LEVEL_SENSOR" else ():
                own = re.sub(r"(?<=_)LEVEL_SENSOR|^LEVEL_SENSOR|(?<=_)SWITCH", state, x.id)
                text = re.sub(rf"\b{state}_{number}\b", own, text)
                text = re.sub(rf"\b{state.lower()}_{number}\b", own.lower(), text)
            text = re.sub(rf"\b{x.kind.device}_{number}\b", x.id, text)
            text = re.sub(rf"\b{x.kind.device.lower()}_{number}\b", x.id.lower(), text)
            nouns = "|".join(sorted(map(re.escape, {*x.nouns, *x.kind.nouns, x.kind.device.lower().replace("_", " ")}), key=len, reverse=True))
            text = re.sub(rf"\b(?:{nouns}) {number}\b", x.words, text)
            text = re.sub(rf"\b(?:{nouns.title()}) {number}\b", x.words.title(), text)
        return text

    def words(self) -> dict[str, str]:
        """How the devices with a name are called, by the id that they have before `restore`."""
        return {f"{x.kind.device}_{n}": x.name for n, x in self.names.items()}


def kind_of(device_id: str) -> str:
    """The kind of a device, whatever it is called: MOTOR for MOTOR_2 and for LEFT_MOTOR."""
    base = re.sub(r"_\d+$", "", device_id)
    if base in _KNOWN:
        return base
    parts = base.split("_")
    return next((_SUFFIXES[s] for i in range(len(parts)) if (s := "_".join(parts[i:])) in _SUFFIXES), base)


def is_light(device_id: str) -> bool:
    """Whether the device is a light with a colour or a name of its own."""
    return kind_of(device_id) == LAMP and not device_id.startswith(LAMP) and device_id != "LIGHT"


def tell_devices_apart(sentences: list[str]) -> Names:
    """Gives every device with a name a number, or says which devices cannot be told apart."""
    names = Names([_COLOUR_LIST.sub(_each_colour, s) for s in sentences])
    names.problems += [(i, f"The {m.group()} is no light that can be switched, and it is not known as an input. Give it another name, for example "
                           "'Sensor 1'.", LIGHT) for i, s in enumerate(names.sentences) for m in _NO_LIGHT.finditer(s)]
    for kind in KINDS:
        names.sentences = [_each_name(kind, s) for s in names.sentences]
        if kind.family:
            _refer_to_family(kind, names)
        if kind.always_named:
            names.sentences = [_full_name(s) for s in names.sentences]
        _tell_apart(kind, names)
    return names


def _tell_apart(kind: Kind, names: Names) -> None:
    sentences = names.sentences
    mentions = [m for i, s in enumerate(sentences) for m in _mentions(kind, i, s)]
    groups = [(i, g) for i, s in enumerate(sentences) for g in _groups(kind, s)]
    named = {m.name.name for m in mentions}
    for m in [m for m in mentions if m.unread in named - {""} and m.name == Name()]:  # "... and drain valve": it is called so elsewhere
        m.start = sentences[m.sentence].rindex(m.unread, 0, m.start)
        m.name, m.words, m.described, m.unread = Name(name=m.unread), sentences[m.sentence][m.start:m.end], m.unread, ""
    known = list(dict.fromkeys(m.name for m in mentions))
    conveyors = _conveyor_motors(sentences) if kind.device == "MOTOR" and groups else []
    same = {}
    for a in known:
        more = [b for b in known if a.leaves_open(b)]
        if len(more) == 1 and (a == Name() or a.name == more[0].name) and not _is_another(mentions, a, more[0]) \
                and not kind.may_differ(a, more[0], {m.noun for m in mentions if m.name == a}):
            same[a] = more[0]
    several = list(dict.fromkeys(same.get(name, name) for name in known))
    if not several:
        if kind.device == "MOTOR" and groups and (conveyors or _driven_by_motors(sentences)):
            _only_conveyors(kind, names, groups, conveyors)
        else:
            _count_out(kind, names, groups)
        return
    for name in several:
        places = {m.place: m for m in mentions if m.place and same.get(m.name, m.name) == name}
        if len(places) > 1:
            said = " and ".join(f"'{m.words} {place}'" for place, m in places.items())
            names.problems.append((max(m.sentence for m in places.values()), f"It is not clear whether {said} are the same {kind.word}. {kind.advice}", kind))
    meant = _meant_here(mentions, same, several)
    for m in [m for m in mentions if m.determiner == "other" and id(m) in meant]:
        m.start = sentences[m.sentence].rindex("other", 0, m.start)  # it is read, so the word goes as well
    several = list(dict.fromkeys(meant.get(id(m), m.name) for m in mentions))
    problems = _unclear(kind, mentions, known, same, several, meant) + _unclear_groups(kind, sentences, groups, mentions, meant, several, conveyors)
    names.problems += [(i, problem, kind) for i, problem in problems]
    names.problems += [(m.sentence, f"'{m.determiner} {m.words}' stands for several {kind.word}s. Name each of them.", None) for m in mentions
                       if m.determiner in _ANY and m.name == Name() and len(several) > 1 and not kind.is_light]
    if _is_clear_already(kind, sentences, mentions, same, several) and not (kind.is_light and problems):
        _say_which(kind, sentences, mentions, groups, meant, several, conveyors)
        return

    if not kind.is_light and not kind.is_input and len(several) > 2 and Name() in several:
        several.remove(Name())  # "the valve" beside two others is one of them, and no valve is drawn before it is said which one
        meant |= {id(m): several[0] for m in mentions if m.name == Name() and id(m) not in meant}
    first = max(names.names, default=900) + 1
    while any(re.search(rf"\b{n}\b", s) for n in range(first, first + len(several)) for s in sentences):
        first += 100
    numbers = {name: n for n, name in enumerate(several, first)}
    said, nouns = {}, {}
    for m in mentions:
        said.setdefault(meant.get(id(m), m.name), m)
        nouns.setdefault(meant.get(id(m), m.name), set()).add(m.noun)
    single = len(several) == 1 and not (kind.always_named and several[0].name)  # it keeps its name
    names.names |= {n: Named(kind, Name(number=name.number).id(kind) if single else name.id(kind), said[name].words, name.name or name.colour, nouns[name])
                    for name, n in numbers.items()}
    for i, sentence in enumerate(sentences):
        changes = [(m.start, m.end, f"{'lamp' if kind.is_light else m.noun} {numbers[meant.get(id(m), m.name)]}") for m in mentions if m.sentence == i]
        changes += [(*g.span(), _listed([f"{'lamp' if kind.is_light else kind.nouns[0]} {numbers[x]}" for x in _members(i, g, mentions, meant, several)]
                                        + conveyors)) for at, g in groups if at == i and len(several) + len(conveyors) > 1]
        sentence = _replaced(sentence, changes)
        sentences[i] = _plain_verbs(sentence) if kind.is_light else sentence


def _is_clear_already(kind: Kind, sentences: list[str], mentions: list[_Mention], same: dict[Name, Name], several: list[Name]) -> bool:
    """A single device, or devices that have a number already."""
    if kind.is_light:
        if any(m.name.name for m in mentions):
            return False  # "the motor light" is no motor, and "the run light" no command
        if len(several) == 1:
            flashes = any(re.search(r"\b(?:flash|blink)", s) for s in sentences)  # "flash the red light": see `flashing`
            return (not same or several[0].number in (None, 1)) and not (flashes and several[0].colour)
        return not same and not any(x.colour or x.name for x in several) and not any(_needs_reading(s) for s in sentences)
    if len(several) > 1:
        return not any(x.name for x in several)
    # "the pump motor" is no pump, and "the start sensor" no command. No other word in front of a device is read either.
    return not any(m.described for m in mentions)


def _say_which(kind: Kind, sentences: list[str], mentions: list[_Mention], groups: list[tuple[int, re.Match]], meant: dict[int, Name],
               several: list[Name], conveyors: list[str]) -> None:
    """Puts the number where only "the motor" is said, and "all motors" for every other way to say it."""
    changes = [(m.sentence, m.start, m.end, f"{m.noun} {meant[id(m)].number}") for m in mentions
               if id(m) in meant and m.name.number is None and (meant[id(m)].number not in (None, 1) or m.determiner == "other")]
    if len(several) + len(conveyors) > 1 and not kind.is_input:
        both = {x.number for x in several} <= {None, 1, 2}
        for i, g in groups:
            word, members = "lamp" if kind.is_light else kind.nouns[0], _members(i, g, mentions, meant, several)
            changes.append((i, *g.span(), f"{'both' if both and g.group('all') == 'both' else 'all'} {word}s" if members == several and not conveyors else
                            _listed([f"{word} {x.number or 1}" if len(several) > 1 or x.number else f"the {word}" for x in members] + conveyors)))
    for i, sentence in enumerate(sentences):
        sentences[i] = _replaced(sentence, [change for at, *change in changes if at == i])


def _count_out(kind: Kind, names: Names, groups: list[tuple[int, re.Match]]) -> None:
    """"Start all three pumps" where no pump has a name or a number: Pump 1, Pump 2 and Pump 3."""
    counts = {n for _, g in groups if (n := _asked(g))}
    if not kind.is_input and not counts:
        names.problems += [(i, _how_many(kind, g.group().strip()), kind) for i, g in groups if g.group("many") and _is_switched_on(names.sentences[i], g)]
    if kind.is_light or kind.is_input or not counts:
        return
    if len(counts) > 1:
        names.problems += [(i, f"'{g.group().strip()}': it is not clear how many {kind.word}s there are. Name each of them.", kind) for i, g in groups[-1:]]
    elif counts != {2}:
        first, *_ = [i for i, g in groups if _asked(g)]
        everyone = _listed([f"{kind.nouns[0]} {n}" for n in range(1, *(n + 1 for n in counts))])
        for i in {i for i, _ in groups}:
            changes = [(*g.span(), everyone if i == first else f"all {kind.nouns[0]}s") for at, g in groups if at == i]
            names.sentences[i] = _replaced(names.sentences[i], changes)


def _conveyor_motors(sentences: list[str]) -> list[str]:
    """"The conveyor motor" is a conveyor, but it is one of "all motors" as well."""
    conveyor = next(k for k in KINDS if k.device == "CONVEYOR")
    return list({m.name: f"the {m.words}" for i, s in enumerate(sentences) for m in _mentions(conveyor, i, s) if m.noun.endswith("motor")}.values())


def _driven_by_motors(sentences: list[str]) -> list[Kind]:
    return [k for k in KINDS if k.device in ("CONVEYOR", "PUMP", "FAN") and any(_mentions(k, i, s) for i, s in enumerate(sentences))]


def _only_conveyors(kind: Kind, names: Names, groups: list[tuple[int, re.Match]], conveyors: list[str]) -> None:
    """"All motors" where no device is called a motor, except for conveyor motors."""
    for i, g in reversed(groups):
        if len(conveyors) == (_asked(g) or len(conveyors)) > 0:
            names.sentences[i] = _replaced(names.sentences[i], [(*g.span(), _listed(conveyors))])
        else:
            problem = f"'{g.group().strip()}': no {kind.word} is named, so it is not clear which are meant. Say 'everything', or name each device."
            names.problems += [(i, problem, k) for k in (kind, *_driven_by_motors(names.sentences))]


def _how_many(kind: Kind, said: str) -> str:
    return f"'{said}' does not say how many {kind.word}s there are. Name each of them, for example '{kind.word.title()} 1 and {kind.word.title()} 2'."


def _is_switched_on(text: str, group: re.Match) -> bool:
    """"Stop all motors" needs no names if the program has a single motor. To start several, it has to be known which they are."""
    return not _STOPPED.search(text[:group.start()]) and not re.match(r"\s+(?:\w+\s+){0,2}(?:off|stops?|close)\b", text[group.end():])


def _replaced(text: str, changes: list) -> str:
    for start, end, words in sorted(changes, reverse=True):
        apart = "," if words[-1].isdigit() and _UNIT.match(text, end) else ""  # "the left pump seconds after": pump 901, but no 901 seconds
        text = text[:start] + words + apart + text[end:]
    return text


def _listed(words: list[str]) -> str:
    return f"{', '.join(words[:-1])} and {words[-1]}" if len(words) > 1 else words[0]


def _full_name(text: str) -> str:
    """"the forward button" → "the forward push button". The start, stop and reset buttons are read already, and "the green button" does not say
    what it is for."""
    read = [e.span for e in _inputs(text)]
    read += [m.span() for m in re.finditer(rf"\b{_COLOUR}\s+button\b", text)]
    return re.sub(r"\bbutton\b", lambda m: m.group() if any(a <= m.start() < b for a, b in read) else "push button", text)


def _refer_to_family(kind: Kind, names: Names) -> None:
    """"Press Start ... release the button": the start button. "The pressure sensor ... the sensor": the pressure sensor."""
    sentences, word = names.sentences, kind.word
    own = [(i, m.start, m.words, m.name) for i, s in enumerate(sentences) for m in _mentions(kind, i, _full_name(s) if kind.always_named else s)
           if m.name != Name() or m.noun != word]
    others = sorted([(i, at, words, device) for i, s in enumerate(sentences) for at, words, device in _family(kind, s)] + own, key=lambda x: x[:2])
    bare = [(i, m) for i, s in enumerate(sentences) for m in re.finditer(rf"\b(?P<which>the|this|that|a|an)\s+(?:same\s+)?{word}\b(?!\s+\d)", s)]
    if not others or any(m.group("which") in _ONE_OF_THEM for _, m in bare):
        return
    for i, sentence in enumerate(sentences):
        changes = []
        for m in [m for at, m in bare if at == i]:
            here = {device: words for at, start, words, device in others if at == i and start < m.start()}
            before = {device: words for at, start, words, device in others if (at, start) < (i, m.start())}
            clear = here if len(here) == 1 else before if len(before) == 1 else {}
            if clear:
                changes.append((*m.span(), f"the {next(iter(clear.values()))}"))
                continue
            named = list(dict.fromkeys(f"'{words}'" for _, _, words, _ in others))
            names.problems.append((i, f"'{m.group()}' can mean {' and '.join(named)}. Say which {word} is meant." if len(named) > 1 else
                                   f"It is not clear whether '{m.group()}' is {named[0]} or another one. Say which {word} is meant.", kind))
        sentences[i] = _replaced(sentence, changes)


def _family(kind: Kind, text: str) -> list[tuple[int, str, str]]:
    """The devices that "the button" or "the sensor" could mean as well: (where, as it is said, device)."""
    found = [(e.span[0], re.sub(r"^(?:press|push|pressing|pushing|hit|hitting) (\w+)$", r"\1 button", e.original), e.canonical)
             for e in _inputs(text) if re.sub(r"_\d+$", "", e.canonical) in kind.family]
    for word in ("start", "stop", "reset"):
        device = f"{word.upper()}_BUTTON"
        if device in kind.family and not any(d.startswith(device) for *_, d in found):
            found += [(at, f"{word} button", device) for at, _ in button_words(text, word)[:1]]
    return sorted(found)


# ── Mentions ──

@lru_cache(maxsize=512)  # each kind of device asks for the same sentences again
def _inputs(text: str) -> list[ParsedEntity]:
    return find_entities(text, INPUT_LOOKUP)


@lru_cache(maxsize=512)
def _outputs(text: str) -> list[ParsedEntity]:
    return find_entities(text, OUTPUT_LOOKUP)


def _each_colour(m: re.Match) -> str:
    the = m.group("the") or ""
    return re.sub(rf"(?:(?:the|a|an)\s+)?\b({_COLOUR})\b", rf"{the}\1 {m.group('kind')}", m.group("first"))


def _each_name(kind: Kind, text: str) -> str:
    """"the fill and drain valves" → "the fill valve and the drain valve"."""
    if kind.is_light:
        return text
    word = rf"(?!(?:{'|'.join(sorted(_ENDS_NAME | _DETERMINERS | _WHICH_ONE | _AS_IT_IS | (set() if kind.states_are_names else _STATES)))}|{NO_NAME.pattern})\b)[a-z]+"
    pattern = re.compile(rf"\bthe\s+(?P<first>{word}(?:\s*,\s*{word})*)\s*,?\s+(?P<and>and|or)\s+(?:the\s+)?(?P<last>{word})\s+(?P<noun>{kind.noun})s\b(?!\s*\d)")

    def each(m: re.Match) -> str:
        words = [*re.split(r"\s*,\s*", m.group("first")), m.group("last")]
        if any(_outputs(w) or _inputs(w) for w in words[:-1]):
            return m.group()  # "the motor and the fill valves"
        devices = [f"the {w} {m.group('noun')}" for w in words]
        return f"{', '.join(devices[:-1])} {m.group('and')} {devices[-1]}"
    return pattern.sub(each, text)


def _entities(kind: Kind, text: str) -> list[ParsedEntity]:
    """The mentions of this kind, but not the "pump" of "the pump light"."""
    inputs = _inputs(text)
    outputs = [o for o in _outputs(text) if not any(i.span[0] <= o.span[0] and o.span[1] <= i.span[1] for i in inputs)]
    everything = sorted(inputs + outputs, key=lambda e: e.span)
    return [e for e, following in zip(everything, [*everything[1:], None])
            if re.sub(r"_\d+$", "", e.canonical) == kind.device and not (following and _describes(text, e, following))]


def _describes(text: str, e: ParsedEntity, following: ParsedEntity) -> bool:
    """Whether a device is only named to say which other one is meant: 'the pump light', 'the motor 1 overload', 'the tank inlet valve'."""
    between = text[e.span[1]:following.span[0]]
    numbered = bool(re.search(r"_\d+$", e.canonical))
    head = re.sub(r"_\d+$", "", following.canonical)
    if not between.isspace() and between.strip() not in _USUAL_NAME or e.original.endswith("s") or e.canonical.endswith("_BUTTON") and head != LAMP \
            or _is_verb(text, *following.span) or re.search(r"\bis\b|^(?:press|push|hit)(?:ing|ting)?\b", following.original):  # "the lamp ... reset is pressed"
        return False
    if numbered and (e.canonical.startswith(head) or head in OUTPUTS and head not in (LAMP, "ALARM") and re.sub(r"_\d+$", "", e.canonical) in INPUTS):
        return False  # "when sensor 1 motor 1 starts"
    return not re.search(r"_\d+$", following.canonical)


def _mentions(kind: Kind, sentence: int, text: str) -> list[_Mention]:
    found: list[_Mention] = []
    entities = _entities(kind, text)
    everything = [*_inputs(text), *_outputs(text)]
    groups = _groups(kind, text)
    for i, e in enumerate(entities):
        start, end = e.span
        if kind.is_light and (_is_verb(text, start, end) or _NO_LIGHT.match(text, start)) or any(g.start() < end and start < g.end() for g in groups) \
                or i + 1 < len(entities) and re.fullmatch(r"leds?", e.original) and not text[end:entities[i + 1].span[0]].strip():  # "led lamp"
            continue
        number = re.search(r"_(\d+)$", e.canonical)
        said = re.sub(r"^(?:\d+(?:st|nd|rd|th)|" + "|".join(_ORDINALS) + r")\s+", "", e.original)
        start = end - len(said)
        before = text[:start]
        head = re.sub(r"\s+(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)$", "", said)
        many = not number and head.endswith("s") and head not in kind.nouns
        head = re.sub(r"s$", "", head) if many or head[:-1] in kind.nouns else head
        label = re.sub(rf"\s*\b{kind.noun}$", "", head) if head not in kind.nouns else ""  # "cooling" in "cooling fan", "blower"
        other = 0 if kind.is_light else max((x.span[1] for x in everything if x.span[1] <= start and not _describes(text, x, e)), default=0)
        words, determiner, beginning, listed, unread = _description(kind, before, bool(_ABOUT_IT.match(text, end)), bool(number), other)
        if head.split()[-1] in ("start", "stop", "reset"):  # "turn it off when reset is pressed": no button is called "when reset"
            words = []
        if head.endswith((" command", " signal")):  # "a new start command", "another start signal": of the same button
            words, determiner = [w for w in words if w not in _WHICH_ONE], "" if determiner in _OTHERS | _ONE_OF_THEM else determiner
        described = " ".join(words)
        if kind.is_light and e.original.startswith("warning"):
            words.append("warning")
        elif label and not kind.is_light:
            words += label.split()
        counted = determiner in _ORDINALS and not re.search(r"\d$", said)
        if counted:
            number = re.match(r"(\d+)", str(_ORDINALS[determiner]))
            beginning = before.rindex(determiner)
        colours = [w for w in words if w in _COLOURS] if kind.is_light else []
        referring = next((w for w in words if w in _WHICH_ONE or not kind.states_are_names and w in _AS_IT_IS), "")
        name = " ".join(w for w in words if w not in colours and w not in _FILLERS and w != referring)
        at = beginning if described or counted else start
        place = re.match(rf"\s+({_WHERE})", text[end:])
        found.append(_Mention(sentence, at, end, Name(" ".join(colours), name, int(number.group(1)) if number else None), text[at:end], head,
                              determiner, many, many and listed, "" if number else unread, referring, counted, described, place.group(1) if place else ""))
    word = kind.device.removesuffix("_BUTTON").lower()
    if word in ("start", "stop", "reset"):  # "when Start is pressed", "a new press of Start 1". But "a new Start press" is one of any start button.
        for start, end in button_words(text, word):
            if not any(e.span[0] < end and start < e.span[1] for e in entities) and not re.search(r"\b(?:new|another|fresh)\s+$", text[:end - len(word)]):
                number = re.match(r"\s+(\d+)\b", text[end:])
                last = end + number.end() if number else end
                found.append(_Mention(sentence, end - len(word), last, Name(number=int(number.group(1)) if number else None), text[end - len(word):last],
                                      f"{word} button", "", False, False, "", "", False, "", ""))
    return sorted(found, key=lambda m: m.start)


def _description(kind: Kind, before: str, is_subject: bool, numbered: bool, other: int) -> tuple[list[str], str, int, bool, str]:
    """The words that describe the device behind this text, its determiner, where they begin, whether a list goes on before them, and what
    may be a name or a command. `other` is where the device before this one ends."""
    ends = _ENDS_NAME - ({"up", "down"} if kind.device == "PUSH_BUTTON" else set())
    said_before = _BEFORE_NAME if kind.is_light else _BEFORE_INPUT if kind.is_input else _BEFORE_NAME | _BEFORE_INPUT | _BEFORE_OUTPUT
    clause = re.search(r"[^,.;:()]*$", before)
    tokens = [(m.group(), clause.start() + m.start()) for m in re.finditer(r"[a-z0-9]+(?:-[a-z0-9]+)*", clause.group()) if clause.start() + m.start() >= other]
    does = {m.end() for m in _THING_DOES.finditer(before)}
    words: list[tuple[str, int]] = []
    for word, at in reversed(tokens):
        if numbered and word in _OF_SEVERAL | _ONE_OF_THEM:
            break  # "each time sensor 1 ...", "subtract one when sensor 1 ..."
        if word in _DETERMINERS:
            while words and words[0][0].isdigit():
                words.pop(0)
            return *_result(kind, words, word, at), False, ""
        if word in ends or at in does or NO_NAME.fullmatch(word) or len(words) == 5:
            break
        words.insert(0, (word, at))
    # Without "the" the name ends at the command: "turn on batch complete light".
    levels = set() if kind.is_light or kind.device == "LEVEL_SENSOR" else _LEVELS
    words, boundary, unread = [], "" if other <= clause.start() else "a device", ""
    for i, (word, at) in reversed(list(enumerate(tokens))):
        if word.isdigit() and i and _DEVICE_WORD.fullmatch(tokens[i - 1][0]):
            words.insert(0, (word, at))  # "when motor 1 overload trips"
            continue
        if word in ends | _STATES | levels | (set() if kind.is_light else said_before) or word.isdigit() or at in does or NO_NAME.fullmatch(word) \
                or numbered and word in _OF_SEVERAL:
            boundary = word
            break
        words.insert(0, (word, at))
    if kind.states_are_names and not words and boundary in _STATES and (
            re.search(rf"\b(?:turn|switch)(?:s|es|ing)?\s+(?:on|off)\s+{boundary}\s+$", before)
            or not kind.is_light and re.search(rf"\b(?:press|push|pressing|pushing|when|if|release)\s+{boundary}\s+$", before)):
        words, boundary = [tokens[-1]], "on"  # "turn on run light", "press open button"
    # "turn on the red light and fault light", "start the left motor, right motor and main motor"
    after_one = re.search(rf"\b{kind.noun}s?\s+(?:\d+\s+)?(?:and|or)\s+$" if kind.is_light else rf"\b{kind.noun}s?(?:\s+\d+)?\s*(?:,|\b)(?:\s*\b(?:and|or|then))*\s+$",
                          before[:words[0][1]] if words else before) and not (words and not kind.is_light and words[0][0] in _MAY_BE_ORDER)
    if numbered and any(not (w in _USUAL_NAME or w.isdigit() or _DEVICE_WORD.fullmatch(w) or kind.is_light and w in _STATES | _LIGHT_NAME) for w, _ in words):
        words = []  # "keeping motor 1", "passing sensor 1", "wen sensor 1 is active"
    if boundary not in said_before and not (is_subject and (kind.is_light or boundary in ("and", "or", "then", ""))) and not after_one \
            and not (kind.is_input and boundary in ("and", "or")) or len(words) > 4:
        unread = " ".join(w for w, _ in words if w not in kind.nouns and w not in ("signal", "pilot")) \
            or (boundary if kind.is_light and boundary in _STATES - _BEFORE_NAME else "")
        words = [w for w in words[-1:] if w[0] in _COLOURS]
        unread = "" if words else unread
    return *_result(kind, words, "", 0), boundary in ("and", "or") or not boundary and before[:clause.start()].endswith(","), unread


def _result(kind: Kind, words: list[tuple[str, int]], determiner: str, at: int) -> tuple[list[str], str, int]:
    if kind.is_light and words and any(re.fullmatch(rf"{_LAMP_WORD}s?", w) for w, _ in words[:-1]):
        words = []
    empty = {"light", "lamp", "led", "indicator", "signal", "pilot"} if kind.is_light else set()  # "the pilot light" is only another word for a lamp
    said = [w for w, _ in words if w not in empty]
    return said, determiner, words[0][1] if words else at


# ── Which one is meant ──

def _is_another(mentions: list[_Mention], bare: Name, other: Name) -> bool:
    """"Start the motor. After 5 seconds, start Motor 2": the motor was spoken of first, so it need not be Motor 2, and not the right motor either."""
    first = {name: next(i for i, m in enumerate(mentions) if m.name == name) for name in (bare, other)}
    return bare == Name() and (other.number != 1 or bool(other.name)) and first[bare] < first[other]


def _meant_here(mentions: list[_Mention], same: dict[Name, Name], several: list[Name]) -> dict[int, Name]:
    """The device of every mention that does not say all of it, as far as the program or its own sentence makes it clear."""
    found: dict[int, Name] = {}
    for i, m in enumerate(mentions):
        if m.name in same:
            found[id(m)] = same[m.name]
            continue
        others = [b for b in several if m.name.leaves_open(b)]
        if len(others) < (1 if m.determiner == "other" else 2) or m.many or m.referring and m.referring not in _AS_IT_IS or m.determiner in _ONE_OF_THEM:
            continue
        earlier = list(dict.fromkeys(found.get(id(x), x.name) for x in mentions[:i] if x.sentence == m.sentence))
        named = [b for b in several if b != Name()]
        if m.determiner == "other" and len(named) == 2 and len(earlier) == 1 and earlier[0] in named:
            found[id(m)] = next(b for b in named if b != earlier[0])
        elif m.determiner not in _OTHERS and not m.referring and len(earlier) == 1 and earlier[0] in others:
            found[id(m)] = earlier[0]  # "Start Motor 2 when ..., and stop the motor when ..."
    return found


def _unclear(kind: Kind, mentions: list[_Mention], known: list[Name], same: dict[Name, Name], several: list[Name],
             meant: dict[int, Name]) -> list[tuple[int, str]]:
    problems: list[tuple[int, str]] = []
    seen: set[Name] = set()
    colours = {name.colour for name in several}
    how = kind.advice
    for m in mentions:
        name, others = meant.get(id(m), m.name), [b for b in known if m.name.leaves_open(b)]
        phrase = f"{m.determiner} {m.words}".strip() if m.determiner not in _ORDINALS else m.words
        named = " and ".join(f"'{_said(mentions, b)}'" for b in others)
        problem = ""
        if m.determiner in _ANY and m.name == Name() and not kind.is_light:
            continue
        if id(m) in meant and m.determiner == "other":
            pass
        elif m.determiner in _OTHERS and len(mentions) > 1 and not (m.determiner == "another" and not kind.is_light and _is_second(m, several)):
            problem = f"'{phrase}' does not say which {kind.word} is meant. {how}"
        elif m.referring and not (m.name.colour or m.name.name or m.name.number) and (len(mentions) > 1 if m.referring in _WHICH_ONE else len(several) > 1):
            problem = f"'{phrase}' does not say which {kind.word} is meant. {how}"
        elif m.determiner in _COUNTS and m.many or m.listed:
            problem = f"'{phrase}' does not name each {kind.word}. {how}"
        elif m.unread and len(known) > 1:
            problem = (f"It is not clear whether '{m.unread} {phrase}' names a {kind.word} or a command. Say 'the {m.unread} {phrase}' if it is a "
                       f"{kind.word}.")
        elif others and id(m) not in meant and (kind.is_light or not _is_first(m, mentions, several)):
            problem = f"'{phrase}' can mean {named}. {how}" if len(others) > 1 else (
                f"It is not clear whether '{phrase}' and {named} are the same {kind.word}. {how}")
        elif m.determiner in _ONE_OF_THEM and name in seen and (kind.is_light or len(several) > 1):
            problem = f"It is not clear whether '{phrase}' is the {kind.word} that was named before or another one. {how}"
        elif m.many and not (name.colour or name.name) and len(several) > 1:
            problem = f"'{phrase}' does not name each {kind.word}. Say 'all {kind.word}s', or name them."
        elif m.many and not kind.is_input:
            problem = _how_many(kind, phrase)
        else:
            alike = next((b for b in several if b != name and name.name and b.name and b.colour == name.colour
                          and (set(name.name.split()) <= set(b.name.split()) or set(b.name.split()) <= set(name.name.split()))
                          and b.name != name.name), None)
            if alike:
                problem = f"It is not clear whether '{phrase}' and '{_said(mentions, alike)}' are the same {kind.word}. {how}"
            elif name.colour == "amber" and colours & (_LIKE_YELLOW - {"amber"}):
                other = next(b for b in several if b.colour in _LIKE_YELLOW - {"amber"})
                problem = f"It is not clear whether '{phrase}' and '{_said(mentions, other)}' are the same light. Use one colour name for each light."
        seen.add(name)
        if problem and problem not in [p for _, p in problems]:
            problems.append((m.sentence, problem))
    return problems


def _is_first(m: _Mention, mentions: list[_Mention], several: list[Name]) -> bool:
    """"Start the motor. After 5 seconds, start the second motor": the motor is the first one, which is not named otherwise."""
    numbered = [x for x in mentions if x.name.number is not None]
    return m.name == Name() and not any(x.number == 1 for x in several) and bool(numbered) and all(x.counted for x in numbered) \
        and not any(x.name for x in several) and mentions.index(m) < mentions.index(numbered[0])


def _is_second(m: _Mention, several: list[Name]) -> bool:
    """"Start Motor 1. After 5 seconds, start another motor": the context engine counts on, so no other motor may have that number."""
    return not any(x.name for x in several) and all(x.number in (None, 1) for x in several)


def _said(mentions: list[_Mention], name: Name) -> str:
    return next(m.words for m in mentions if m.name == name)


# ── All of them ──

def _groups(kind: Kind, text: str) -> list[re.Match]:
    """'all the motors', 'both motors', 'every motor', 'the two motors', 'the motors': all of them, whatever they are called."""
    said = re.finditer(rf"(?:\b(?P<all>all|both|every|each)(?:\s+(?:single|one))?(?:\s+of)?(?:\s+(?:the|these|those))?\s+|\b(?:the|these|those)\s+)?"
                       rf"(?:\b(?P<count>{'|'.join(_COUNTS)}|\d+)\s+)?\b(?P<noun>{kind.noun})(?P<many>s?)\b(?!\s*\d)", text)
    found = []
    for m in said:
        if m.group("all"):
            if m.group("many") or m.group("all") in ("every", "each"):
                found.append(m)
        elif m.group("many") and not kind.is_light and not kind.is_input and not _SOME_OF.search(text[:m.start()]) \
                and (m.start("noun") > m.start() or not (before := re.search(r"([a-z]+)\s+$", text[:m.start()])) or before.group(1) in _BEFORE_ALL):
            found.append(m)
    return found


def _asked(group: re.Match) -> int | None:
    """How many devices the words stand for, if they say it."""
    count = group.group("count")
    return 2 if group.group("all") == "both" else int(count) if (count or "").isdigit() else _COUNTS.index(count) + 2 if count else None


def _members(sentence: int, group: re.Match, mentions: list[_Mention], meant: dict[int, Name], several: list[Name]) -> list[Name]:
    """All of them. But "both motors" are the two that were named so far, even if a third one comes later."""
    before = list(dict.fromkeys(meant.get(id(m), m.name) for m in mentions if (m.sentence, m.start) < (sentence, group.start())))
    return before if len(before) == _asked(group) else several


def _unclear_groups(kind: Kind, sentences: list[str], groups: list[tuple[int, re.Match]], mentions: list[_Mention], meant: dict[int, Name],
                    several: list[Name], conveyors: list[str]) -> list[tuple[int, str]]:
    problems = []
    everyone = len(several) + len(conveyors)
    first = min((m.sentence, m.start) for m in mentions)
    for i, g in groups:
        said, asked, name_them = g.group().strip(), _asked(g), f"Name each {kind.word}."
        if kind.is_input and not any(x.name for x in several):
            continue  # `binding` reads "all sensors"
        if asked and asked != len(_members(i, g, mentions, meant, several)) + len(conveyors) and (
                everyone > 1 or not kind.is_light and not kind.is_input and (several[0].name or first < (i, g.start()))):
            named = f"{everyone} {kind.word}s are named" if everyone > 1 else f"only one {kind.word} is named"
            problems.append((i, f"'{said}': {named}, so it is not clear which are meant. {name_them}"))
        elif g.group("all") in ("every", "each") and re.search(r"\bits\b", sentences[i][g.end():]):
            problems.append((i, f"'{said} ... its': this is something else for each {kind.word}. Say it in one sentence for each of them."))
        elif g.group("many") and not asked and everyone == 1 and not kind.is_input and _is_switched_on(sentences[i], g):
            problems.append((i, _how_many(kind, said)))
        elif not g.group("all") and not asked and everyone > 2 and not _STOPPED.search(sentences[i]):
            problems.append((i, f"'{said}': {everyone} {kind.word}s are named, so it is not clear which are meant. Say 'all {kind.word}s', or name them."))
    return problems


# ── "light" as a verb ──

def _is_verb(text: str, start: int, end: int) -> bool:
    """'light the lamp', 'the lamp lights up'."""
    return bool(re.fullmatch(r"lights?", text[start:end]) and (
        re.match(rf"\s+(?:(?:the|a|an|both|all)\s+(?:[a-z]+\s+){{0,4}}?)?{_LAMP_WORD}s?\b|\s+up\b", text[end:])
        or re.search(rf"\b{_LAMP_WORD}(?:\s+\d+)?\s+(?:(?:also|then|would|will|should|must|does|do|not)\s+)*$", text[:start])))


def _plain_verbs(text: str) -> str:
    text = re.sub(r"\b((?:lamp|light) \d+)\s+lights(?:\s+up)?\b", r"\1 comes on", text)
    text = re.sub(r"\b((?:lamp|light) \d+\s+(?:also\s+|then\s+)?(?:should|must|will|does\s+not|do\s+not))\s+light(?:\s+up)?\b", r"\1 turn on", text)
    return re.sub(r"\blight(?:\s+up)?(?=\s+(?:the\s+|both\s+)?(?:lamp|light) \d)", "turn on", text)


def _needs_reading(text: str) -> bool:
    """'all lights', or 'lights' as a verb. "All lamps" is read by the context engine."""
    return any(g.group("noun") != "lamp" or g.group("count") or g.group("all") not in ("all", "both") for g in _groups(LIGHT, text)) or any(
        _is_verb(text, *m.span()) for m in re.finditer(r"\blights?\b", text))
