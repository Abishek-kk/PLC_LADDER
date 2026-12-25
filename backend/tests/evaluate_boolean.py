"""Compare the generated ladder with hand-labelled Boolean behaviour. Run: python tests/evaluate_boolean.py [-v] [set]

Both run side by side as PLC programs on the same input signals, so the comparison does not
depend on how the ladder is built: contacts, memory bits and step sequences are all allowed.
"""

import pathlib
import random
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from test_ir import Ladder  # noqa: E402

DATASET = pathlib.Path(__file__).with_name("boolean_dataset.txt")
_SHORT = {"START": "START_BUTTON", "STOP": "STOP_BUTTON", "RESET": "RESET_BUTTON", "ESTOP": "EMERGENCY_STOP"}
_WORDS = {"and", "or", "not", "HELD", "RISE", "FALL", "TON"}


def load(name: str | None = None) -> list[tuple[str, str]]:
    found, current = [], ""
    for line in DATASET.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
        elif line and not line.startswith("#") and name in (None, current):
            found.append(tuple(part.strip() for part in line.split("=>")))
    return found


def _full(name: str) -> str:
    m = re.fullmatch(r"([SM])(\d)", name)
    return f"{'SENSOR' if m[1] == 'S' else 'MOTOR'}_{m[2]}" if m else _SHORT.get(name, name)


class Expected:
    """A PLC that evaluates the label once per scan."""

    def __init__(self, label: str):
        self.rules = []
        for rule in label.split(";"):
            output, _, logic = rule.partition(" = ")
            timer = re.match(r"TON ([\d.]+): ", logic)
            logic = logic[timer.end():] if timer else logic
            names = set(re.findall(r"[A-Z][A-Z0-9_]*", logic)) - _WORDS
            for n in sorted(names, key=len, reverse=True):
                logic = re.sub(rf"\b{n}\b", f'on["{_full(n)}"]', logic)
            logic = re.sub(r"(RISE|FALL)\(on\[(.*?)\]\)", r"\1(\2)", logic)
            self.rules.append((_full(output.strip()), compile(logic, label, "eval"), float(timer[1]) if timer else 0,
                               {_full(n) for n in names}))
        targets = {r[0] for r in self.rules}
        self.outputs = {t for t in targets if not re.fullmatch(r"T\d", t)}
        self.inputs = sorted(set().union(*(r[3] for r in self.rules)) - targets)
        self.on = dict.fromkeys([*self.inputs, *targets], False)
        self.before: dict[str, bool] | None = None
        self.held = dict.fromkeys(targets, False)
        self.elapsed = dict.fromkeys(targets, 0.0)

    def _scan(self, dt: float) -> None:
        was = self.before or self.on
        edges = {"RISE": lambda n: self.on[n] and not was[n], "FALL": lambda n: was[n] and not self.on[n]}
        for output, logic, delay, _ in self.rules:
            enabled = bool(eval(logic, {"on": self.on, "HELD": self.held[output], **edges}))
            self.held[output] = enabled
            self.elapsed[output] = self.elapsed[output] + dt if enabled else 0.0
            self.on[output] = enabled and (not delay or self.elapsed[output] >= delay - 1e-9)
        self.before = {n: self.on[n] for n in self.on}

    def run(self, seconds: float, **signals: bool) -> set[str]:
        self.on.update(signals)
        for _ in range(4):
            self._scan(0.0)
        for _ in range(round(seconds * 10)):
            self._scan(0.1)
        return {o for o in self.outputs if self.on[o]}


def difference(ladder: Ladder, label: str, changes: int = 250) -> str:
    """The first input signals after which the ladder and the label disagree, or ''."""
    expected = Expected(label)
    random_ = random.Random(1)
    longest = max(r[2] for r in expected.rules)
    signals = dict.fromkeys(expected.inputs, False)
    driven = {r["outputs"][0]["name"] for r in ladder.rungs if not r["outputs"][0]["address"].startswith("M")}
    if driven != expected.outputs:
        return f"it drives {sorted(driven)} instead of {sorted(expected.outputs)}"
    ladder.on.update(signals)
    for _ in range(changes):
        for name in random_.sample(expected.inputs, k=random_.choice([1, 1, 1, min(2, len(signals))])):
            signals[name] = not signals[name]
        seconds = random_.choice([0, longest / 2, longest + 0.5]) if longest else 0
        got = ladder.run(seconds, **signals)
        got = {n for n in ladder.on if ladder.on[n] and n in driven}
        wanted = expected.run(seconds, **signals)
        if got != wanted:
            return (f"with {[n for n, on in signals.items() if on]} on, {sorted(got)} instead of {sorted(wanted)} runs")
    return ""


def judge(text: str, label: str) -> tuple[str, str]:
    """('correct' | 'refused' | 'wrong', explanation). Refusing is safe; 'wrong' means a ladder that misbehaves."""
    ladder = Ladder(text)
    withheld = ladder.result["ir_validation"]["withheld"]
    if not ladder.rungs or withheld or ladder.result["ir_validation"]["status"] != "valid":
        reasons = [i["message"] for i in ladder.result["program"]["issues"] if i["severity"] == "error"][-1:]
        why = "; ".join(withheld.values()) or " ".join(reasons)
        return ("correct" if label == "REFUSE" else "refused"), why
    if label == "REFUSE":
        return "wrong", "it should have been refused"
    problem = difference(ladder, label)
    return ("wrong", problem) if problem else ("correct", "")


def evaluate(name: str | None = None) -> dict[str, list[tuple[str, str, str]]]:
    outcome: dict[str, list] = {"correct": [], "refused": [], "wrong": []}
    for text, label in load(name):
        kind, why = judge(text, label)
        outcome[kind].append((text, label, why))
    return outcome


if __name__ == "__main__":
    names = [a for a in sys.argv[1:] if a != "-v"]
    result = evaluate(names[0] if names else None)
    total = sum(map(len, result.values()))
    for kind, items in result.items():
        print(f"{kind:8} {len(items):3} / {total}  ({len(items) / total:.0%})")
        for text, label, why in items if "-v" in sys.argv and kind != "correct" else []:
            print(f"  - {text}\n      expected: {label}\n      {why}")
