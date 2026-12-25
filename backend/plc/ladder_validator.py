"""Checks that the rungs, and the drawing made of them, say exactly what their equations say.

Nothing is taken over from the rung generator or the layout. A rung is compared with its
equation by truth value. The drawing is read the way a person reads it: from the positions of
symbols and wires alone, by following every connection from the left rail to the coil.
"""

from __future__ import annotations

import math
import re
from collections import Counter as Tally
from dataclasses import dataclass
from typing import Iterable

from .boolean_engine import Equation, Role, expand_edges
from .boolean_validator import done_bits, example
from .expressions import (
    SIGNALS, And, Constant, Equal, Expression, Memory, Not, NotEqual, all_of, any_of, evaluate, literal, negate,
    satisfying_values, substitute,
)
from .ir import CoilType, ComponentType, Contact, ContactType, Network, PLCComponent, Rung, Series
from .ladder_generator import NAME
from .program_ir import DeviceRole, ProgramIR


@dataclass(frozen=True)
class Fault:
    target: str  # the output or bit whose rung is wrong
    reason: str


def check_ladder(ir: ProgramIR, equations: list[Equation], rungs: list[Rung], diagram: dict) -> list[Fault]:
    """What is wrong with the rungs or, if they are right, with their drawing."""
    return check_rungs(ir, equations, rungs) or check_diagram(rungs, diagram)


# ── The shape of a circuit: ("CONTACT", name, "NO"), ("AND", part, ...) or ("OR", part, ...) ──

Shape = tuple


def _join(kind: str, parts: Iterable[Shape]) -> Shape:
    """Parts in series ("AND") or in parallel ("OR"), in an order that does not depend on how they are drawn."""
    flat = [x for p in parts for x in (p[1:] if p[0] == kind else (p,))]
    return flat[0] if len(flat) == 1 else (kind, *sorted(flat))


def _shape_of_network(network: Network) -> Shape:
    if isinstance(network, Contact):
        return "CONTACT", network.name, network.contact.value
    if isinstance(network, Series):
        return _join("AND", map(_shape_of_network, network.items))
    return _join("OR", map(_shape_of_network, network.branches))


def _shape_of_logic(e: Expression, value: bool = True) -> Shape:
    """The contacts that the brackets of the equation ask for, each one once."""
    if isinstance(e, SIGNALS):
        return "CONTACT", e.id, "NO" if value else "NC"
    if isinstance(e, Constant):
        return ("AND",) if e.value == value else ("OR",)
    if isinstance(e, Not):
        return _shape_of_logic(e.arg, not value)
    if isinstance(e, (Equal, NotEqual)):
        same = isinstance(e, Equal) == value
        return _join("OR", [_join("AND", [_shape_of_logic(e.left, v), _shape_of_logic(e.right, v == same)])
                            for v in (True, False)])
    kind = "AND" if isinstance(e, And) == value else "OR"
    joined = _join(kind, [_shape_of_logic(a, value) for a in e.args])
    return _join(kind, dict.fromkeys(joined[1:])) if joined[0] == kind else joined


def _contacts_in(shape: Shape) -> set[tuple[str, str]]:
    return {shape[1:]} if shape[0] == "CONTACT" else {c for part in shape[1:] for c in _contacts_in(part)}


# ── Rungs against equations ──

def check_rungs(ir: ProgramIR, equations: list[Equation], rungs: list[Rung]) -> list[Fault]:
    faults = [Fault(o.name, f"the rung {what} {value} is used more than once.")
              for what, values in (("id", [r.id for r in rungs]), ("number", [r.number for r in rungs]))
              for value, count in Tally(values).items() if count > 1
              for r in rungs if value in (r.id, r.number) for o in r.outputs]
    references = _References(ir, equations)
    drawn: dict[str, list[Rung]] = {}
    for rung in rungs:
        for coil in rung.outputs:
            drawn.setdefault(coil.name, []).append(rung)
            reason = references.fault(rung)
            faults += [Fault(coil.name, reason)] if reason else []
    done = {block: Memory(id=bit) for block, bit in done_bits(equations).items()}
    for e in equations:
        reason = _rung_fault(e, drawn.get(e.target, []), done)
        faults += [Fault(e.target, reason)] if reason else []
    asked = [e.target for e in equations]
    faults += [Fault(name, "it has a coil that no equation asks for.") for name in drawn if name not in asked]
    if not faults and list(drawn) != asked:
        # The PLC works from top to bottom, so another order can mean another behaviour.
        faults += [Fault(name, "its rung is not at the place where its logic was checked.")
                   for name, other in zip(drawn, asked) if name != other]
    return faults


class _References:
    """Every name on a rung must exist, be what it is shown as, and keep one address of its own."""

    def __init__(self, ir: ProgramIR, equations: list[Equation]):
        self.types = {d.id: ComponentType.DIGITAL_OUTPUT if d.role == DeviceRole.OUTPUT
                      else ComponentType.DIGITAL_INPUT for d in ir.devices}
        self.types |= {e.target: ComponentType.MEMORY for e in equations if e.role == Role.MEMORY}
        self.address_of: dict[str, str] = {}
        self.name_at: dict[str, str] = {}

    def fault(self, rung: Rung) -> str | None:
        for c in [*rung.contacts, *rung.outputs]:
            if reason := self._component_fault(c):
                return reason
        for coil in rung.outputs:
            if coil.type == ComponentType.DIGITAL_INPUT:
                return f"{coil.name} is an input, so no coil can switch it."
        block = rung.logic.timer or rung.logic.counter
        return self._address_fault(block.id, block.name) if block else None

    def _component_fault(self, c: PLCComponent) -> str | None:
        if c.name not in self.types:
            return f"it refers to {c.name}, which does not exist."
        if c.type != self.types[c.name]:
            return f"{c.name} is shown as {c.type.value} but is {self.types[c.name].value}."
        return self._address_fault(c.name, c.address)

    def _address_fault(self, name: str, address: str) -> str | None:
        if not name or not address:
            return f"{name or address or 'a device'} has no {'address' if name else 'name'}."
        if self.address_of.setdefault(name, address) != address:
            return f"{name} has two addresses, {self.address_of[name]} and {address}."
        if self.name_at.setdefault(address, name) != name:
            return f"{name} and {self.name_at[address]} share the address {address}."
        return None


def _rung_fault(e: Equation, rungs: list[Rung], done: dict[str, Memory]) -> str | None:
    if not rungs:
        return "its coil is missing from the ladder."
    coils = [c.coil for r in rungs for c in r.outputs if c.name == e.target]
    if coils not in ([CoilType.NORMAL], [CoilType.SET], [CoilType.SET, CoilType.RESET]):
        return f"{len(rungs)} rungs switch it against each other."
    if rungs[-1].number - rungs[0].number != len(rungs) - 1:
        return "its reset does not come directly after its set."

    def read(x: Expression) -> Expression:
        return substitute(expand_edges(x), done)

    condition, first = read(e.condition), _conducts(rungs[0].network)
    if coils == [CoilType.NORMAL]:
        reason = _logic_fault(condition, first, rungs[0].network)
        if not reason and rungs[0].expression != e.as_drawn({block: bit.id for block, bit in done.items()}).text:
            reason = "the logic written above its rung is not its own."
    else:
        itself = Memory(id=e.target)
        held = any_of([first, itself])  # what the (R) rung finds, because it comes second
        reset = [substitute(_conducts(r.network), {e.target: held}) for r in rungs[1:]]
        reason = _difference(condition, all_of([held, *map(negate, reset)]))
    if reason:
        return reason

    timer, counter = rungs[0].logic.timer, rungs[0].logic.counter
    if (timer and (timer.id, timer.type, timer.preset)) != (e.timer and (e.timer.id, e.timer.type, e.timer.preset)):
        return f"its timer is {_block(timer)} instead of {_block(e.timer)}."
    if (counter and (counter.id, counter.type, counter.preset)) != (
            e.counter and (e.counter.id, e.counter.type, e.counter.preset)):
        return f"its counter is {_block(counter)} instead of {_block(e.counter)}."
    if counter and (e.counter.reset or counter.reset):
        if not e.counter.reset or not counter.reset:
            return f"the reset of {counter.id} is {'missing' if e.counter.reset else 'not asked for'}."
        reason = _logic_fault(read(e.counter.reset), _conducts(counter.reset), counter.reset)
        return f"the reset of {counter.id} is wrong: {reason}" if reason else None
    return None


def _block(block) -> str:
    return f"{block.id} ({block.type.value}, preset {block.preset:g})" if block else "missing"


def _conducts(network: Network) -> Expression:
    """When current flows through the network."""
    if isinstance(network, Contact):
        return literal(Memory(id=network.name), network.contact == ContactType.NO)
    if isinstance(network, Series):
        return all_of(map(_conducts, network.items))
    return any_of(map(_conducts, network.branches))


def _logic_fault(wanted: Expression, drawn: Expression, network: Network) -> str | None:
    reason = _difference(wanted, drawn)
    if not reason and _shape_of_logic(wanted) != _shape_of_network(network):
        reason = "its contacts are not grouped like the brackets of its equation."
    return reason


def _difference(wanted: Expression, drawn: Expression) -> str | None:
    """Why the two are not the same for every combination of signals, in terms of contacts."""
    values = satisfying_values(NotEqual(left=wanted, right=drawn))
    if values is None:
        return None
    asked, present = _contacts_in(_shape_of_logic(wanted)), _contacts_in(_shape_of_logic(drawn))
    for name, kind in sorted(asked - present):
        other = "NC" if kind == "NO" else "NO"
        if (name, other) in present - asked:
            return f"the contact of {name} is {other} instead of {kind}."
        return f"an {kind} contact of {name} is missing."
    for name, kind in sorted(present - asked):
        return f"it has an {kind} contact of {name} that its equation does not ask for."
    values = {**dict.fromkeys((name for name, _ in asked), False), **values}
    if evaluate(drawn, values):
        return f"a branch bypasses a condition: it would be on although its equation is false ({example(values)})."
    return f"it would stay off although its equation is true ({example(values)})."


# ── The drawing against the rungs ──

def check_diagram(rungs: list[Rung], diagram: dict) -> list[Fault]:
    elements = diagram["elements"]
    rails = {e["side"]: e for e in elements if e["type"] == "rail"}
    places = {r["number"]: r for r in diagram["rungs"]}
    faults, bottom = [], -math.inf
    for rung in rungs:
        own = [e for e in elements if e["rung"] == rung.number]
        place = places.get(rung.number)
        if len(rails) != 2 or not place:
            reason = "it is missing from the drawing."
        elif place["y"] < bottom:
            reason = "its rung overlaps the one above it."
        else:
            reason = _space_fault(own, place, rails, diagram) or _circuit_fault(rung, own, rails)
        bottom = place["y"] + place["height"] if place else bottom
        faults += [Fault(o.name, f"in the drawing, {reason}") for o in rung.outputs] if reason else []
    return faults


Box = tuple[float, float, float, float]  # left, top, right, bottom


def _box(e: dict) -> Box:
    if "width" in e:
        return e["x"], e["y"], e["x"] + e["width"], e["y"] + e["height"]
    if e["type"] in ("wire", "rail"):
        x1, x2 = e.get("x1", e.get("x")), e.get("x2", e.get("x"))
        return min(x1, x2), min(e["y1"], e["y2"]), max(x1, x2), max(e["y1"], e["y2"])
    return e["x"], e["y"], e["x"], e["y"]


def _touch(a: Box, b: Box) -> bool:
    return max(a[0], b[0]) <= min(a[2], b[2]) and max(a[1], b[1]) <= min(a[3], b[3])


def _overlap(a: Box, b: Box) -> bool:
    """Whether they share more than an edge. A wire has no width, so it counts as soon as it enters the other box."""
    def inside(low: float, high: float, start: float, end: float) -> bool:
        return start < low < end if low == high else max(low, start) < min(high, end)
    return inside(a[0], a[2], b[0], b[2]) and inside(a[1], a[3], b[1], b[3])


def _label(e: dict) -> str:
    return e.get("name") or e.get("text", "")[:30]


def _space_fault(elements: list[dict], place: dict, rails: dict, diagram: dict) -> str | None:
    """Everything is inside its rung, no two things overlap, and no wire runs through anything."""
    solid = [e for e in elements if "width" in e]
    wires = [e for e in elements if e["type"] == "wire"]
    for e in elements:
        left, top, right, bottom = _box(e)
        margins = e["type"] == "rung_label"
        if left < (0 if margins else rails["left"]["x"]) or right > (rails["left"] if margins else rails["right"])["x"] \
                or top < place["y"] or bottom > place["y"] + place["height"] or bottom > diagram["height"]:
            return f"{_label(e) or 'a wire'} lies outside the space of its rung."
        if e.get("name") and len(e["name"]) * NAME[1] > e["width"]:
            return f"the name {e['name']} does not fit its symbol."
    for i, e in enumerate(solid):
        for other in solid[i + 1:]:
            if _overlap(_box(e), _box(other)):
                return f"{_label(e)} and {_label(other)} overlap."
        for wire in wires:
            if _overlap(_box(wire), _box(e)):
                return f"a wire bridges the contact of {e['name']}." if e["type"] == "contact" else \
                    f"a wire runs through {_label(e)}."
    for i, a in enumerate(wires):
        for b in wires[i + 1:]:
            across, down = sorted((_box(a), _box(b)), key=lambda box: box[0] == box[2])
            if across[1] == across[3] and down[0] == down[2] and across[0] < down[0] < across[2] \
                    and down[1] < across[1] < down[3]:
                return "two wires cross each other without a junction."
    return None


class _Connections:
    """Which points are joined by wires."""

    def __init__(self, wires: list[Box]):
        self.wires = wires
        self.group = list(range(len(wires)))
        for i, a in enumerate(wires):
            for j in range(i):
                if _touch(a, wires[j]) and self.group[i] != self.group[j]:
                    old, new = self.group[i], self.group[j]
                    self.group = [new if g == old else g for g in self.group]

    def at(self, x: float, y: float):
        """The same value for every point of one connected piece of wire. A loose end is a piece of its own."""
        point = (x, y, x, y)
        return next((g for g, wire in zip(self.group, self.wires) if _touch(point, wire)), point)


def _circuit_fault(rung: Rung, elements: list[dict], rails: dict) -> str | None:
    """Follow the wires from the left rail and compare what is found with the rung."""
    found: dict[str, list[dict]] = {}
    for e in elements:
        found.setdefault(e["type"], []).append(e)
    coils, blocks = found.get("coil", []), found.get("timer", []) + found.get("counter", [])
    wanted = rung.outputs[0]
    if [(c["name"], c["address"], c["coilType"]) for c in coils] != [(wanted.name, wanted.address, wanted.coil.value)]:
        return f"the coil of {wanted.name} is missing or wrong."
    if {(c["name"], c["address"]) for c in found.get("contact", [])} != {(c.name, c.address) for c in rung.contacts}:
        return "the names or addresses of its contacts are not those of the rung."
    if " ".join(e["text"] for e in found.get("text", []) if e["role"] == "expression") != rung.expression:
        return "the logic written above the rung is incomplete."

    net = _Connections([_box(w) for w in [*found.get("wire", []), rails["left"], rails["right"]]])
    coil = coils[0]
    left, right = (net.at(rails[side]["x"], coil["lineY"]) for side in ("left", "right"))
    into_coil = net.at(coil["x"], coil["lineY"])
    if net.at(coil["x"] + coil["width"], coil["lineY"]) != right or right in (left, into_coil):
        return "the coil is not connected to the right rail."
    edges = [(net.at(c["x"], c["lineY"]), net.at(c["x"] + c["width"], c["lineY"]),
              ("CONTACT", c["name"], c["contactType"])) for c in found.get("contact", [])]

    circuits = [(into_coil, rung.network)]
    if blocks or rung.logic.timer or rung.logic.counter:
        reason, circuits = _block_circuits(rung, blocks, net, into_coil)
        if reason:
            return reason
    for end, network in circuits:
        fed = _fed_through(edges, left, end)
        edges = [e for e in edges if e not in fed]
        shape = _reduce(fed, left, end)
        if shape is None:
            return "its contacts do not form a circuit from the left rail to the coil."
        if shape != _shape_of_network(network):
            return "its contacts are connected differently from the rung."
    return f"the contact of {edges[0][2][1]} leads nowhere." if edges else None


def _block_circuits(rung: Rung, blocks: list[dict], net: _Connections, into_coil) -> tuple[str | None, list]:
    """The input pins of the timer or counter with what must feed each of them, or what is wrong with the block."""
    config = rung.logic.timer or rung.logic.counter
    if not config or len(blocks) != 1:
        return "its timer or counter block is missing or not asked for.", []
    block, reset = blocks[0], getattr(config, "reset", None)
    kind = block.get("timerType") or block.get("counterType")
    if (block["name"], block["address"], kind) != (config.id, config.name, config.type.value):
        return f"the block {block['name']} ({kind}) is not the one of the rung.", []
    pins = {p["name"]: p for p in block["pins"]}
    names = {"CTU": ("CU", "R", "PV"), "CTD": ("CD", "LD", "PV")}.get(kind, ("IN", None, "PT"))
    if not {*filter(None, names), "Q"} <= set(pins):
        return f"the block {block['name']} lacks a pin.", []
    preset = pins[names[2]]["value"]
    if not math.isclose(_seconds(preset) if rung.logic.timer else float(preset or "nan"), config.preset, abs_tol=1e-9):
        return f"the preset of {block['name']} is {preset} instead of {config.preset:g}.", []

    def at(pin: dict):
        return net.at(block["x"] + (block["width"] if pin["side"] == "right" else 0), pin["y"])

    if not pins["Q"]["wired"] or at(pins["Q"]) != into_coil:
        return f"{block['name']} does not drive the coil.", []
    circuits = [(at(pins[names[0]]), rung.network)] + ([(at(pins[names[1]]), reset)] if reset else [])
    if into_coil in [end for end, _ in circuits]:
        return f"a wire bridges {block['name']}.", []
    fed = {names[0]} | ({names[1]} if reset else set())
    if {p["name"] for p in block["pins"] if p["wired"]} != fed | {"Q"}:
        return f"the wrong pins of {block['name']} are connected.", []
    return None, circuits


def _seconds(text: str) -> float:
    """Read an IEC time such as T#1m30s back."""
    m = re.fullmatch(r"T#(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?(?:(\d+)ms)?", text)
    if not m:
        return math.nan
    return sum(int(n or 0) * size for n, size in zip(m.groups(), (86_400_000, 3_600_000, 60_000, 1000, 1))) / 1000


def _fed_through(edges: list, start, end) -> list:
    """The contacts on the way to `end`, not counting those that are only linked to it through the rail."""
    reached, found = {end}, []
    while True:
        more = [e for e in edges if e not in found and (set(e[:2]) - {start}) & reached]
        if not more:
            return found
        found += more
        reached |= {point for e in more for point in e[:2]} - {start}


def _reduce(edges: list, start, end) -> Shape | None:
    """Replace contacts in parallel and in series by one, again and again, until one is left between start and end."""
    if start == end:
        return None if edges else ("AND",)
    circuit = [(frozenset(e[:2]), e[2]) for e in edges]
    while True:
        between: dict[frozenset, list[Shape]] = {}
        for ends, shape in circuit:
            between.setdefault(ends, []).append(shape)
        circuit = [(ends, _join("OR", shapes)) for ends, shapes in between.items()]
        points = Tally(point for ends, _ in circuit for point in ends)
        middle = next((p for p, count in points.items() if count == 2 and p not in (start, end)), None)
        if middle is None:
            break
        (a, first), (b, second) = [c for c in circuit if middle in c[0]]
        circuit = [c for c in circuit if middle not in c[0]] + [((a | b) - {middle}, _join("AND", [first, second]))]
    return circuit[0][1] if len(circuit) == 1 and circuit[0][0] == {start, end} else None
