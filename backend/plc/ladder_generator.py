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

    for inp in rung.inputs:
        el = _make_contact(inp, x, start_y)
        elements.append(el)
        elements.append({
            "type": "wire",
            "x1": x, "y1": main_line_y,
            "x2": x + CELL_W, "y2": main_line_y,
        })
        x += CELL_W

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

    total_height = CELL_H

    if rung.branches:
        branch_start_x = RAIL_X + RUNG_LABEL_W
        after_inputs_x = branch_start_x + CELL_W * len(rung.inputs)

        for b_idx, branch in enumerate(rung.branches):
            branch_y = start_y + (b_idx + 1) * CELL_H
            branch_line_y = branch_y + CELL_H // 2
            bx = branch_start_x

            elements.append({
                "type": "wire",
                "x1": branch_start_x, "y1": main_line_y,
                "x2": branch_start_x, "y2": branch_line_y,
            })

            for comp in branch:
                el = _make_contact(comp, bx, branch_y)
                elements.append(el)
                elements.append({
                    "type": "wire",
                    "x1": bx, "y1": branch_line_y,
                    "x2": bx + CELL_W, "y2": branch_line_y,
                })
                bx += CELL_W

            elements.append({
                "type": "wire",
                "x1": bx, "y1": branch_line_y,
                "x2": after_inputs_x, "y2": branch_line_y,
            })
            elements.append({
                "type": "wire",
                "x1": after_inputs_x, "y1": main_line_y,
                "x2": after_inputs_x, "y2": branch_line_y,
            })

            total_height = max(total_height, (b_idx + 2) * CELL_H)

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
