"""Compare generated sequences with the hand-labelled dataset. Run: python tests/evaluate_sequences.py [-v]"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from plc.pipeline import process_text  # noqa: E402
from plc.program_ir import ProgramIR, SignalState  # noqa: E402

DATASET = pathlib.Path(__file__).with_name("sequence_dataset.txt")


def load() -> list[tuple[str, str]]:
    lines = [x for x in DATASET.read_text(encoding="utf-8").splitlines() if x and not x.startswith("#")]
    return [tuple(part.strip() for part in line.split("=>")) for line in lines]


def normalise(label: str) -> str:
    """Order of outputs in a step carries no meaning."""
    steps = [s.strip().split(" > ") for s in label.split(";")]
    return "; ".join(f"{' '.join(sorted(s[0].split()))} > {s[1]}" if len(s) == 2 else s[0] for s in steps)


def _end(ir: ProgramIR, plan: dict, step: dict) -> str:
    if not step["transitions"]:
        return "end"
    move = step["transitions"][0]
    signals = "|".join("&".join(sorted(
        ("" if c.state == SignalState.ON else "!") + c.source for c in map(ir.condition, alternative)
        if c.source not in plan["outputs"])) for alternative in move["trigger"])
    text = f"{ir.timer(move['timer']).preset:g}s" if move["timer"] else signals or "next"
    target = next(s["number"] for s in plan["steps"] if s["id"] == move["to"])
    return text if target == step["number"] + 1 else f"{text} loop{target}"


def actual(text: str) -> str:
    result = process_text(text)
    ir = ProgramIR.model_validate(result["ir"])
    if not result["program"]["rungs"]:
        return "REFUSE"
    if not result["sequences"]:
        return "NONE"
    described = []
    for plan in result["sequences"]:
        steps = [(" ".join(sorted(s["active_outputs"])) or "-", _end(ir, plan, s)) for s in plan["steps"]]
        described.append("; ".join(f"{on} > {end}" for on, end in steps if end != "next")
                         + (" ?" if plan["repeat"] == "UNSPECIFIED" else ""))
    partly = " (incomplete)" if result["ir_validation"]["withheld"] else ""
    return " + ".join(described) + partly


def evaluate() -> dict[str, list[tuple[str, str, str]]]:
    outcome: dict[str, list] = {"correct": [], "refused": [], "wrong": []}
    for text, label in load():
        got, expected = actual(text), normalise(label)
        kind = "correct" if got == expected else "refused" if got == "REFUSE" else "wrong"
        outcome[kind].append((text, expected, got))
    return outcome


if __name__ == "__main__":
    results = evaluate()
    total = sum(map(len, results.values()))
    print(f"{total} labelled instructions: {len(results['correct'])} correct, "
          f"{len(results['refused'])} refused although they are valid, {len(results['wrong'])} wrong")
    for kind in ("wrong", "refused"):
        for text, expected, got in results[kind] if "-v" in sys.argv else []:
            print(f"\n{kind.upper()}: {text}\n  expected {expected}\n  got      {got}")
