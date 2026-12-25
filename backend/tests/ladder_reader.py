"""Reads a ladder back from its equations, its rungs, its drawing or its SVG, and runs it like a PLC.

Written against the formats alone, it shares no code with the generator, the layout or the
checker. In a drawing, current simply flows along everything that touches.
"""

import re
import xml.etree.ElementTree as ElementTree
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Callable

from plc.pipeline import process_text
from test_boolean_logic import value

Signals = dict[str, bool]


@dataclass
class Rung:
    coil: str
    kind: str  # NORMAL, SET or RESET
    feeds: list[Callable[[Signals], bool]]  # what arrives at the coil, or at the inputs of its block
    block: tuple[str, float] | None = None  # type and preset of a timer or counter


# ── From the logic and from the structured rungs ──

def from_equations(result: dict) -> list[Rung]:
    done = {(e["timer"] or e["counter"])["id"]: e["target"] for e in result["logic"] if e["timer"] or e["counter"]}

    def reader(tree):
        return lambda on: value(tree, on | {block: on.get(bit, False) for block, bit in done.items()})

    rungs = []
    for e in result["logic"]:
        block = e["timer"] or e["counter"]
        reset = e["counter"] and e["counter"]["reset"]
        rungs.append(Rung(e["target"], "NORMAL", [reader(e["condition"]), *([reader(reset)] if reset else [])],
                          block and (block["type"], block["preset"])))
    return rungs


def conducts(network: dict, on: Signals) -> bool:
    if network["kind"] == "CONTACT":
        return on[network["name"]] == (network["contact"] == "NO")
    if network["kind"] == "SERIES":
        return all(conducts(i, on) for i in network["items"])
    return any(conducts(b, on) for b in network["branches"])


def from_rungs(result: dict) -> list[Rung]:
    def reader(network):
        return lambda on: conducts(network, on)

    rungs = []
    for r in result["program"]["rungs"]:
        block = r["logic"]["timer"] or r["logic"]["counter"]
        reset = block and block.get("reset")
        coil, = r["outputs"]
        rungs.append(Rung(coil["name"], coil["coil"].value, [reader(r["network"]), *([reader(reset)] if reset else [])],
                          block and (block["type"].value, block["preset"])))
    return rungs


def notation(network: dict) -> str:
    """`A [B | /C D]`: contacts in series follow each other, parallel branches stand in brackets."""
    if network["kind"] == "CONTACT":
        return ("/" if network["contact"] == "NC" else "") + network["name"]
    if network["kind"] == "SERIES":
        return " ".join(map(notation, network["items"]))
    return "[" + " | ".join(map(notation, network["branches"])) + "]"


# ── From a drawing ──

Line = tuple[float, float, float, float]
Point = tuple[float, float]


def _touch(a: Line, b: Line) -> bool:
    return all(max(min(a[i], a[i + 2]), min(b[i], b[i + 2])) <= min(max(a[i], a[i + 2]), max(b[i], b[i + 2]))
               for i in (0, 1))


class Circuit:
    """Wires, and contacts that connect their two ends while they are closed."""

    def __init__(self, wires: list[Line], contacts: list[tuple[Point, Point, str, str]]):
        self.pieces: list[list[Line]] = []
        for wire in wires:
            touching = [p for p in self.pieces if any(_touch(wire, w) for w in p)]
            self.pieces = [p for p in self.pieces if p not in touching] + [[wire, *sum(touching, [])]]
        self.contacts = [(self.piece(left), self.piece(right), name, kind) for left, right, name, kind in contacts]

    def piece(self, point: Point):
        """Which connected piece of wire is at the point; a bare point counts as a piece of its own."""
        return next((i for i, p in enumerate(self.pieces) if any(_touch((*point, *point), w) for w in p)), point)

    def between(self, start: Point, goal: Point) -> Callable[[Signals], bool]:
        start, goal = self.piece(start), self.piece(goal)

        def flows(on: Signals) -> bool:
            live = {start}
            while True:
                more = {end for a, b, name, kind in self.contacts if (a in live) != (b in live)
                        and on[name] == (kind == "NO") for end in (a, b)} - live
                if not more:
                    return goal in live
                live |= more
        return flows


def _seconds(text: str) -> float:
    assert re.fullmatch(r"T#(\d+(ms|[dhms]))+", text), text
    size = {"d": 86400, "h": 3600, "m": 60, "s": 1, "ms": 0.001}
    return round(sum(int(n) * size[unit] for n, unit in re.findall(r"(\d+)(ms|[dhms])", text)), 6)


def _preset(kind: str, text: str) -> float:
    return int(text) if kind.startswith("CT") else _seconds(text)


def from_drawing(diagram: dict) -> list[Rung]:
    """The rungs as the elements show them: positions, names and symbols only."""
    of = defaultdict(list)
    for e in diagram["elements"]:
        of[e["type"]].append(e)
    if not of["coil"]:
        return []
    rail = next(e["x"] for e in of["rail"] if e["side"] == "left")
    rungs = []
    for coil in sorted(of["coil"], key=lambda e: e["y"]):
        own = {kind: [e for e in found if e["rung"] == coil["rung"]] for kind, found in of.items()}
        y = coil["lineY"]
        circuit = Circuit(
            [(w["x1"], w["y1"], w["x2"], w["y2"]) for w in own["wire"]] + [(r["x"], r["y1"], r["x"], r["y2"]) for r in of["rail"]],
            [((c["x"], c["lineY"]), (c["x"] + c["width"], c["lineY"]), c["name"], c["contactType"]) for c in own.get("contact", [])])
        blocks = own.get("timer", []) + own.get("counter", [])
        if not blocks:
            rungs.append(Rung(coil["name"], coil["coilType"], [circuit.between((rail, y), (coil["x"], y))]))
            continue
        block, = blocks
        kind = block.get("timerType") or block.get("counterType")
        left = [p for p in block["pins"] if p["side"] == "left"]
        output, = [p for p in block["pins"] if p["name"] == "Q"]
        assert circuit.piece((block["x"] + block["width"], output["y"])) == circuit.piece((coil["x"], y))
        preset, = [p["value"] for p in left if p["value"]]
        rungs.append(Rung(coil["name"], coil["coilType"],
                          [circuit.between((rail, p["y"]), (block["x"], p["y"])) for p in left if p["wired"]],
                          (kind, _preset(kind, preset))))
    return rungs


def from_svg(svg: str) -> list[Rung]:
    """The rungs as the browser shows them: lines, slashes, letters and texts."""
    root = ElementTree.fromstring(re.sub(r"\sxmlns=\"[^\"]*\"", "", svg))

    def lines(element, css):
        return [tuple(float(e.get(k)) for k in ("x1", "y1", "x2", "y2")) for e in element.iter("line") if e.get("class") == css]

    def texts(element, css):
        return ["".join(e.itertext()) for e in element.iter("text") if css in (e.get("class") or "").split()]

    groups = [g for g in root.iter("g") if g.find("title") is not None]
    contacts = []
    for g in groups:
        bars = sorted(lines(g, "contact"))
        if bars:
            (left, top, _, bottom), (right, *_) = bars
            y = (top + bottom) / 2
            contacts.append(((left, y), (right, y), *texts(g, "name"), "NC" if lines(g, "slash") else "NO"))
    circuit = Circuit(lines(root, "wire") + lines(root, "rail"), contacts)
    rail = min(x for x, *_ in lines(root, "rail"))

    blocks = []
    for g in [g for g in groups if g.find("rect") is not None]:
        x, y, width = (float(g.find("rect").get(k)) for k in ("x", "y", "width"))
        left = sorted((y1, x2) for _, y1, x2, _ in lines(g, "wire") if x2 == x)
        (output, *_), = [w for w in lines(g, "wire") if w[0] == x + width]
        preset, = ["".join(e.itertext()) for e in g.iter("text") if e.get("class") == "end" and float(e.get("x")) < x]
        kind, = texts(g, "kind")
        blocks.append(([(x2, y1) for y1, x2 in left], (output, left[0][0]), (kind, _preset(kind, preset))))

    rungs = []
    for g in sorted([g for g in groups if g.find("path") is not None], key=lambda g: lines(g, "wire")[0][1]):
        (_, y, end, _), _ = sorted(lines(g, "wire"))
        kind = {"": "NORMAL", "S": "SET", "R": "RESET"}["".join(texts(g, "letter"))]
        name, = texts(g, "name")
        block = next((b for b in blocks if circuit.piece(b[1]) == circuit.piece((end, y))), None)
        goals = block[0] if block else [(end, y)]
        rungs.append(Rung(name, kind, [circuit.between((rail, at[1]), at) for at in goals], block and block[2]))
    return rungs


# ── Running it ──

@dataclass
class _Block:
    """IEC 61131-3 timers and counters."""
    kind: str
    preset: float
    elapsed: float = 0.0
    count: int = 0
    before: bool = False
    running: bool = False

    pins: dict = field(default_factory=dict)  # as they are after the last scan

    def scan(self, inputs: list[bool], dt: float) -> bool:
        output = self._output(inputs, dt)
        power, reset = inputs[0], inputs[1:] == [True]
        self.pins = {"Q": output, "CU": power, "CD": power, "R": reset, "LD": reset, "CV": self.count, "PV": self.preset} \
            if self.kind.startswith("CT") else {"IN": power, "Q": output, "ET": self.elapsed, "PT": self.preset - 1e-9}
        return output

    def _output(self, inputs: list[bool], dt: float) -> bool:
        power, reset = inputs[0], inputs[1:] == [True]
        rising, falling, self.before = power and not self.before, self.before and not power, power
        if self.kind == "CTU":
            self.count = 0 if reset else self.count + rising
            return self.count >= self.preset
        if self.kind == "CTD":  # at zero, and so "done", until it is loaded for the first time
            self.count = self.preset if reset else max(self.count - rising, 0)
            return self.count == 0
        if self.kind == "TON":
            self.elapsed = self.elapsed + dt if power and not rising else 0.0  # the time starts with the scan that sees the change
            return power and self._reached
        if self.kind == "TOF":
            self.elapsed = 0.0 if power or falling else self.elapsed + dt * self.running
            self.running = power or (self.running and not self._reached)
            return self.running
        assert self.kind == "TP"
        if rising and not self.running:
            self.running, self.elapsed = True, 0.0
        elif self.running:
            self.elapsed += dt
            self.running = not self._reached
        return self.running

    @property
    def _reached(self) -> bool:
        return self.elapsed >= self.preset - 1e-9


@dataclass
class Plc:
    rungs: list[Rung]
    on: Signals = field(default_factory=lambda: defaultdict(bool))

    def __post_init__(self):
        self.blocks = [_Block(*r.block) if r.block else None for r in self.rungs]

    def scan(self, dt: float = 0.0) -> None:
        for rung, block in zip(self.rungs, self.blocks):
            inputs = [f(self.on) for f in rung.feeds]
            power = block.scan(inputs, dt) if block else inputs[0]
            if rung.kind == "NORMAL":
                self.on[rung.coil] = power
            elif power:
                self.on[rung.coil] = rung.kind == "SET"


SCAN = 0.02  # seconds between two scans of a time plan, as in a real PLC


@dataclass
class Timeline:
    """When every output was on, as (from, to) in seconds after the beginning of the plan."""
    on: dict[str, list[tuple[float, float]]]

    def __getitem__(self, output: str) -> list[tuple[float, float]]:
        return self.on[output]

    @classmethod
    def of(cls, scan: Callable[[float, Signals], set[str]], outputs: set[str], seconds: float, signals: dict[str, list[tuple[float, float]]]) -> "Timeline":
        """Plays a time plan. `scan` runs one scan, so many seconds after the last one and with these inputs, and returns the outputs that are on."""
        on: dict[str, list[list[float]]] = {o: [] for o in outputs}
        running: set[str] = set()
        for tick in range(round(seconds / SCAN) + 1):
            time = round(tick * SCAN, 3)
            now = scan(SCAN if tick else 0.0, {name: any(a <= time < b for a, b in spans) for name, spans in signals.items()}) & outputs
            for o in now - running:
                on[o].append([time, time])
            for o in now | running:
                on[o][-1][1] = time
            running = now
        return cls({o: [(a, b) for a, b in spans] for o, spans in on.items()})

    def at(self, time: float) -> set[str]:
        return {o for o, spans in self.on.items() if any(a <= time < b for a, b in spans)}

    def is_like(self, slack: float = 0.5, **expected: list[tuple[float, float]]) -> bool:
        """Whether every output was on at these times and at no other. A few scans pass between a signal and its effect."""
        return set(expected) == set(self.on) and all(
            len(spans) == len(self.on[o]) and all(abs(x - y) <= slack for a, b in zip(spans, self.on[o]) for x, y in zip(a, b))
            for o, spans in expected.items())


class Program:
    """One instruction as equations, rungs and drawing, run side by side. All must agree after every scan."""

    def __init__(self, text: str, latching: str = "SEAL_IN", power_up: str = "INITIAL_VALUES"):
        self.result = process_text(text, latching, power_up)
        self.outputs = {o["name"] for o in self.result["program"]["all_outputs"]}
        self.plcs = {"equations": Plc(from_equations(self.result)), "rungs": Plc(from_rungs(self.result)),
                     "drawing": Plc(from_drawing(self.result["diagram"]))}

    def _scan(self, dt: float) -> None:
        states = {}
        for name, plc in self.plcs.items():
            plc.scan(dt)
            states[name] = {n for n, on in plc.on.items() if on}
        assert len(set(map(frozenset, states.values()))) == 1, states

    def run(self, seconds: float = 0.0, **signals: bool) -> set[str]:
        """Change inputs, let the program settle and time pass. Returns the outputs that are on."""
        for plc in self.plcs.values():
            plc.on.update(signals)
        for dt in [0.0] * 4 + [0.1] * round(seconds * 10):
            self._scan(dt)
        on = self.plcs["drawing"].on
        return {o for o in self.outputs if on[o]}

    def press(self, button: str) -> set[str]:
        self.run(**{button: True})
        return self.run(**{button: False})

    def play(self, seconds: float, **signals: list[tuple[float, float]]) -> Timeline:
        """Plays a time plan, scan by scan: `SENSOR_1=[(3, 4)]` is on from 3 s to 4 s, and `START_BUTTON=[(0, 0.5)]` is a press.

        Returns when every output was on. An input that is not named keeps its state.
        """
        return Timeline.of(lambda dt, on: self.scan(dt, **on)[1], self.outputs, seconds, signals)

    def block(self, block_id: str) -> dict:
        """The entry of a timer or counter in the table of the result."""
        found, = [t for t in self.result["timers_counters"] if t["id"] == block_id]
        return found

    def pins(self, block_id: str) -> dict:
        """What is at the inputs and outputs of a block after the last scan."""
        coil, values = self.block(block_id)["drives"], []
        for plc in self.plcs.values():
            values += [b.pins for r, b in zip(plc.rungs, plc.blocks) if b and r.coil == coil]
        assert len(values) == 3 and values.count(values[0]) == 3, values
        return values[0]

    def state(self, block_id: str) -> str:
        """The state of a block by the rules of the table. Exactly one of them may be true."""
        pins = self.pins(block_id)
        true = [rule["state"] for rule in self.block(block_id)["states"] if eval(  # noqa: S307 - our own table
            rule["when"].replace("NOT", "not").replace("AND", "and").replace(" = ", " == "), {}, dict(pins))]
        assert len(true) == 1, (block_id, pins, true)
        return true[0]

    def stored(self) -> set[str]:
        """Every memory bit and output that is on."""
        plc = self.plcs["drawing"]
        return {r.coil for r in plc.rungs if plc.on[r.coil]}

    def scan(self, dt: float = 0.0, **signals: bool) -> tuple[set[str], set[str]]:
        """One single scan, `dt` seconds after the last one: what was stored before it and what is stored after it."""
        earlier = self.stored()
        for plc in self.plcs.values():
            plc.on.update(signals)
        self._scan(dt)
        return earlier, self.stored()

    def power_cycle(self, survives: set[str] | None = None) -> None:
        """Power fails and returns; no scan has run yet. Inputs stay as they are.

        `survives` are the bits and outputs a PLC keeps without power, together with the counts behind them. By default
        those are the ones declared RETAIN. Timers begin again.
        """
        memory = self.result["memory"]["elements"]
        kept_counts = survives if survives is not None else {
            coil for m in memory if m["kind"] == "COUNTER" and m["retain"] for coil in m["read_by"]}
        if survives is None:
            survives = {m["id"] for m in memory if m["retain"]}
        for plc in self.plcs.values():
            for rung, block in zip(plc.rungs, plc.blocks):
                plc.on[rung.coil] = plc.on[rung.coil] and rung.coil in survives
                if block:
                    count = block.count if rung.coil in kept_counts else 0
                    block.elapsed, block.count, block.before, block.running = 0.0, count, False, False
