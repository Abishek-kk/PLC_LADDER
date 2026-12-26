"""Lays the rungs out as drawable elements for SVG rendering. It adds positions, never logic.

Contacts, coils and blocks connect at the left and right edge of their cell, at the height
`lineY`. Wires are drawn only where something is connected and never through a cell, so the
circuit can be read back from the elements alone; `ladder_validator` does exactly that.
"""

from __future__ import annotations

import textwrap

from .ir import (
    Coil, CoilType, Contact, ContactType, CounterConfig, CounterType, LadderProgram, Network, Rung, Series,
    TimerConfig, contacts,
)

RAIL_X = 64        # left power rail, with the rung numbers to the left of it
MARGIN = 24        # free space at the top, the bottom and to the right of the right rail
MIN_WIDTH = 760
LEAD = 16          # wire between the left rail and the first symbol
ROW = 64           # height of one row of contacts
LINE = 36          # the wire of a row, measured from the top of the row
RUNG_GAP = 30
JOIN = 10          # wire on either side of the vertical lines that join parallel branches
MIN_CELL = 84
PIN = 24           # distance between the pins of a block
BOX = 92           # width of the box of a block
STUB = 12          # wire between the box and the edge of its cell

# Font size and widest average character in px. The client draws the texts in these sizes.
NAME = (11, 6.7)
TEXTS = {"warning": (13, 8.4), "heading": (12, 7.2), "title": (12, 7.2), "expression": (11, 6.7), "instruction": (11, 6.4),
         "note": (11, 6.4)}
TEXT_LINE = 16

POLARITY_NOTE = (
    "Every contact assumes an input that is on while its button is pressed or its sensor detects. For an input wired "
    "the other way round, such as a normally closed (fail-safe) Stop button, use the opposite contact.")
SAFETY_NOTE = "Stopping by PLC logic does not replace a safety-rated emergency-stop circuit."

_CONTACT_WORDS = {ContactType.NO: ("Normally open", "on"), ContactType.NC: ("Normally closed", "off")}
_COIL_WORDS = {CoilType.NORMAL: "On while the rung conducts", CoilType.SET: "Set: switches on and stays on",
               CoilType.RESET: "Reset: switches off and stays off"}
_COUNTER_PINS = {CounterType.CTU: ("CU", "R"), CounterType.CTD: ("CD", "LD")}


def generate_diagram(program: LadderProgram) -> dict:
    """Convert a LadderProgram into drawable elements for SVG rendering.

    A drawing of an incomplete ladder says so itself, above and below the rungs, so that an exported picture says it as well.
    """
    coil_width = max([_cell(o.name) for r in program.rungs for o in r.outputs], default=MIN_CELL)
    needed = [LEAD + max(map(_width, _networks(r))) + _block_width(r) for r in program.rungs]
    right = max(RAIL_X + max(needed, default=0) + LEAD + coil_width, MIN_WIDTH - MARGIN)
    page = _Page(right, coil_width)

    warning = _incomplete(program.withheld) if program.incomplete and program.rungs else ""
    y = page.text("warning", warning, MARGIN) + TEXT_LINE / 2 if warning else MARGIN
    y = page.text("heading", f"{program.title}: {program.notation}", y) + TEXT_LINE
    top, rungs = y - TEXT_LINE / 2, []
    for rung in program.rungs:
        bottom = page.draw(rung, y)
        rungs.append({"id": rung.id, "number": rung.number, "y": y, "height": bottom - y})
        y = bottom + RUNG_GAP
    page.rung = None
    if rungs:
        page.add("rail", side="left", x=RAIL_X, y1=top, y2=y - TEXT_LINE)
        page.add("rail", side="right", x=right, y1=top, y2=y - TEXT_LINE)
        if warning:
            y = page.text("warning", warning, y) + TEXT_LINE / 2
        y = page.text("note", POLARITY_NOTE, y)
        if any(r.logic.stop_conditions for r in program.rungs):
            y = page.text("note", SAFETY_NOTE, y)
    return {"elements": page.elements, "rungs": rungs, "width": right + MARGIN, "height": y + MARGIN,
            "railX": RAIL_X, "rightRailX": right, "incomplete": bool(warning)}


def _incomplete(withheld: list[str]) -> str:
    missing = f"There is no rung for {', '.join(withheld)}." if withheld else "Not every instruction was understood."
    return f"INCOMPLETE - DO NOT USE. {missing} Answer the open questions and generate the ladder again."


def time_literal(seconds: float) -> str:
    """The IEC 61131-3 form of a duration: 90 s is T#1m30s, half a second is T#500ms."""
    rest = round(seconds * 1000)
    parts = []
    for unit, size in (("d", 86_400_000), ("h", 3_600_000), ("m", 60_000), ("s", 1000), ("ms", 1)):
        count, rest = divmod(rest, size)
        parts += [f"{count}{unit}"] if count else []
    return "T#" + ("".join(parts) or "0ms")


# ── Sizes ──

def _cell(name: str) -> float:
    return max(MIN_CELL, round(len(name) * NAME[1]) + 16)


def _width(network: Network) -> float:
    if isinstance(network, Contact):
        return _cell(network.name)
    if isinstance(network, Series):
        return sum(map(_width, network.items))
    return max(map(_width, network.branches), default=0) + 4 * JOIN


def _rows(network: Network) -> int:
    if isinstance(network, Contact):
        return 1
    if isinstance(network, Series):
        return max(map(_rows, network.items), default=1)
    return max(1, sum(map(_rows, network.branches)))


def _networks(rung: Rung) -> list[Network]:
    reset = rung.logic.counter.reset if rung.logic.counter else None
    return [rung.network, *([reset] if reset else [])]


def _preset(block: TimerConfig | CounterConfig) -> str:
    return time_literal(block.preset or 0) if isinstance(block, TimerConfig) else str(block.preset)


def _block_width(rung: Rung) -> float:
    block = rung.logic.timer or rung.logic.counter
    return max(BOX, _cell(block.id)) + STUB + round(len(_preset(block)) * NAME[1]) + 16 if block else 0


# ── Drawing ──

class _Page:
    def __init__(self, right: float, coil_width: float):
        self.right = right
        self.coil_width = coil_width
        self.rung: int | None = None  # number of the rung the next elements belong to
        self.elements: list[dict] = []

    def add(self, kind: str, **values) -> None:
        self.elements.append({"type": kind, "rung": self.rung, **values})

    def wire(self, x1: float, y1: float, x2: float, y2: float) -> None:
        if (x1, y1) != (x2, y2):
            self.add("wire", x1=x1, y1=y1, x2=x2, y2=y2)

    def text(self, role: str, text: str, y: float) -> float:
        """Write the text between the rails, on as many lines as it needs. Returns where the next one can start."""
        size, char = TEXTS[role]
        x = RAIL_X + LEAD / 2
        for line in textwrap.wrap(text, int((self.right - LEAD / 2 - x) / char), break_on_hyphens=False):
            self.add("text", role=role, x=x, y=y, width=round(len(line) * char), height=TEXT_LINE, text=line, size=size)
            y += TEXT_LINE
        return y

    def draw(self, rung: Rung, y: float) -> float:
        """Draw the rung with its top at y and return its bottom."""
        self.rung = rung.number
        y = self.text("title", rung.description, y)
        y = self.text("expression", rung.expression, y)
        if rung.instructions:
            y = self.text("instruction", "From " + "; ".join(f'"{i.text}"' for i in rung.instructions), y)

        line, bottom = y + LINE, y + ROW * _rows(rung.network)
        block, coil_x = rung.logic.timer or rung.logic.counter, self.right - self.coil_width
        end = coil_x - _block_width(rung)
        self.add("rung_label", x=MARGIN / 2, y=line - TEXT_LINE / 2, width=RAIL_X - MARGIN, height=TEXT_LINE,
                 text=str(rung.number))
        self.feed(rung.network, line, end)
        if isinstance(block, TimerConfig):
            bottom = max(bottom, self.block("timer", block, end, y, coil_x, [_pin("IN", line, wired=True)], "PT", "ET"))
        elif block:
            reset_line = line + (bottom - y if block.reset else PIN)
            if block.reset:
                self.feed(block.reset, reset_line, end)
                bottom += ROW * _rows(block.reset)
            count, reset = _COUNTER_PINS[block.type]
            pins = [_pin(count, line, wired=True), _pin(reset, reset_line, wired=bool(block.reset))]
            bottom = max(bottom, self.block("counter", block, end, y, coil_x, pins, "PV", "CV"))
        for coil in rung.outputs:
            self.coil(coil, coil_x, y)
        return bottom

    def feed(self, network: Network, line: float, end: float) -> None:
        """The network between the left rail and `end`."""
        self.wire(RAIL_X, line, RAIL_X + LEAD, line)
        self.place(network, RAIL_X + LEAD, line, end)

    def place(self, network: Network, x: float, line: float, end: float) -> None:
        """Draw the network with its first row at height `line`; what it leaves free before `end` becomes wire."""
        if isinstance(network, Contact):
            self.contact(network, x, line)
            self.wire(x + _width(network), line, end, line)
        elif isinstance(network, Series):
            for item in network.items:
                self.place(item, x, line, x + _width(item))
                x += _width(item)
            self.wire(x, line, end, line)
        elif network.branches:
            right = x + _width(network)
            self.wire(x, line, x + JOIN, line)
            self.wire(right - JOIN, line, end, line)
            rows = []
            for branch in network.branches:
                rows.append(line)
                self.wire(x + JOIN, line, x + 2 * JOIN, line)
                self.place(branch, x + 2 * JOIN, line, right - 2 * JOIN)
                self.wire(right - 2 * JOIN, line, right - JOIN, line)
                line += ROW * _rows(branch)
            for side in (x + JOIN, right - JOIN):
                self.wire(side, rows[0], side, rows[-1])
                for row in rows[:-1]:
                    self.add("node", x=side, y=row)

    def contact(self, c: Contact, x: float, line: float) -> None:
        kind, state = _CONTACT_WORDS[c.contact]
        self.add("contact", contactType=c.contact.value, x=x, y=line - LINE, width=_cell(c.name), height=ROW, lineY=line,
                 name=c.name, address=c.address,
                 description=_words(f"{kind} contact: conducts while {c.name} is {state}", c.description))

    def coil(self, c: Coil, x: float, y: float) -> None:
        self.add("coil", coilType=c.coil.value, x=x, y=y, width=self.coil_width, height=ROW, lineY=y + LINE, name=c.name,
                 address=c.address, description=_words(_COIL_WORDS[c.coil], c.description))

    def block(self, kind: str, block: TimerConfig | CounterConfig, x: float, y: float, end: float,
              inputs: list[dict], preset: str, value: str) -> float:
        """A timer or counter block. `inputs` are its pins for contacts; the preset is written beside its own pin."""
        line = y + LINE
        last = inputs[-1]["y"] + PIN
        box_width = max(BOX, _cell(block.id))
        pins = [*inputs, _pin(preset, last, value=_preset(block)),
                _pin("Q", line, side="right", wired=True), _pin(value, line + PIN, side="right")]
        bottom = last + PIN + TEXT_LINE
        self.add(kind, x=x, y=y, width=end - x, height=bottom - y, boxX=end - STUB - box_width, boxY=line - PIN / 2 - 2,
                 boxWidth=box_width, boxHeight=last - line + PIN, name=block.id, address=block.name, pins=pins,
                 preset=block.preset, **{f"{kind}Type": block.type.value},
                 description=f"{block.type.value} {kind} {block.id}, preset {_preset(block)}")
        return bottom


def _pin(name: str, y: float, side: str = "left", wired: bool = False, value: str = "") -> dict:
    """A connection of a block. Only a wired one reaches the edge of the cell."""
    return {"name": name, "side": side, "y": y, "wired": wired, "value": value}


def _words(*parts: str) -> str:
    return ". ".join(p for p in parts if p)
