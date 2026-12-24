"""Generate ladder diagram layout data from IR for SVG rendering."""

from __future__ import annotations

from .ir import LadderProgram, Rung, PLCComponent, ContactType


CELL_W = 120
CELL_H = 60
RAIL_X = 40
RIGHT_RAIL_MARGIN = 100
RUNG_LABEL_W = 50


def generate_diagram(program: LadderProgram) -> dict:
    """Convert a LadderProgram into drawable elements for SVG rendering."""
    elements: list[dict] = []
    rung_y_positions: list[dict] = []

    y = 40

    for rung in program.rungs:
        rung_data = _layout_rung(rung, y)
        elements.extend(rung_data["elements"])
        rung_y_positions.append({"number": rung.number, "y": y, "height": rung_data["height"]})
        y += rung_data["height"] + 20

    total_width = max((e.get("x", 0) + e.get("width", 0) for e in elements), default=600) + RIGHT_RAIL_MARGIN
    total_width = max(total_width, 700)
    total_height = y + 40

    return {
        "elements": elements,
        "rungs": rung_y_positions,
        "width": total_width,
        "height": total_height,
        "railX": RAIL_X,
        "rightRailX": total_width - RAIL_X,
    }


def _layout_rung(rung: Rung, start_y: int) -> dict:
    elements: list[dict] = []
    x = RAIL_X + RUNG_LABEL_W

    elements.append({
        "type": "rung_label",
        "x": RAIL_X,
        "y": start_y,
        "text": str(rung.number),
        "width": RUNG_LABEL_W,
        "height": CELL_H,
    })

    main_line_y = start_y + CELL_H // 2

    def place(contacts: list[PLCComponent], left: int, right: int, row_y: int) -> None:
        for i, comp in enumerate(contacts):
            elements.append(_make_contact(comp, left + i * CELL_W, row_y))
        elements.append({
            "type": "wire",
            "x1": left, "y1": row_y + CELL_H // 2,
            "x2": right, "y2": row_y + CELL_H // 2,
        })

    series = rung.inputs[:rung.branch_start]
    if series:
        place(series, x, x + CELL_W * len(series), start_y)
        x += CELL_W * len(series)

    # Only this section is bridged by the branches; an empty first path would short them out.
    paths = [p for p in [rung.inputs[rung.branch_start:], *rung.branches] if p]
    if paths:
        left, right = x, x + CELL_W * max(len(p) for p in paths)
        for row, path in enumerate(paths):
            place(path, left, right, start_y + row * CELL_H)
            if row:
                for side in (left, right):
                    elements.append({
                        "type": "wire",
                        "x1": side, "y1": main_line_y,
                        "x2": side, "y2": main_line_y + row * CELL_H,
                    })
        x = right

    if rung.logic.timer:
        el = {
            "type": "timer",
            "x": x, "y": start_y,
            "width": CELL_W, "height": CELL_H,
            "name": rung.logic.timer.name,
            "timerType": rung.logic.timer.type.value,
            "preset": rung.logic.timer.preset,
        }
        elements.append(el)
        elements.append({
            "type": "wire",
            "x1": x, "y1": main_line_y,
            "x2": x + CELL_W, "y2": main_line_y,
        })
        x += CELL_W

    if rung.logic.counter:
        el = {
            "type": "counter",
            "x": x, "y": start_y,
            "width": CELL_W, "height": CELL_H,
            "name": rung.logic.counter.name,
            "counterType": rung.logic.counter.type.value,
            "preset": rung.logic.counter.preset,
        }
        elements.append(el)
        elements.append({
            "type": "wire",
            "x1": x, "y1": main_line_y,
            "x2": x + CELL_W, "y2": main_line_y,
        })
        x += CELL_W

    for out in rung.outputs:
        el = _make_coil(out, x, start_y)
        elements.append(el)
        elements.append({
            "type": "wire",
            "x1": x, "y1": main_line_y,
            "x2": x + CELL_W, "y2": main_line_y,
        })
        x += CELL_W

    total_height = CELL_H * max(1, len(paths))

    return {"elements": elements, "height": total_height}


def _make_contact(comp: PLCComponent, x: int, y: int) -> dict:
    return {
        "type": "contact",
        "contactType": comp.contact.value,
        "x": x, "y": y,
        "width": CELL_W, "height": CELL_H,
        "name": comp.name,
        "address": comp.address,
        "description": comp.description,
    }


def _make_coil(comp: PLCComponent, x: int, y: int) -> dict:
    return {
        "type": "coil",
        "x": x, "y": y,
        "width": CELL_W, "height": CELL_H,
        "name": comp.name,
        "address": comp.address,
        "description": comp.description,
    }
