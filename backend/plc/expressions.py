"""Typed Boolean expression trees: the only form in which logic travels between IR and rungs.

An expression is built from signals (devices, memory bits, steps, timers, counters, edges)
joined by AND, OR, NOT, EQUAL and NOT_EQUAL. Every rewrite here keeps the truth table.
"""

from __future__ import annotations

from itertools import product
from math import prod
from typing import Annotated, Callable, Iterable, Iterator, Literal, Mapping, Union

from pydantic import BaseModel, ConfigDict, Field


class _Node(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _Signal(_Node):
    id: str

    @property
    def key(self) -> str:
        """Name of the variable this signal stands for."""
        return self.id


class Device(_Signal):
    """A physical input or output being on."""
    op: Literal["DEVICE"] = "DEVICE"


class Memory(_Signal):
    """An internal bit such as a run memory."""
    op: Literal["MEMORY"] = "MEMORY"


class StepActive(_Signal):
    """A sequence step being the current one."""
    op: Literal["STEP"] = "STEP"


class TimerDone(_Signal):
    op: Literal["TIMER_DONE"] = "TIMER_DONE"


class CounterDone(_Signal):
    op: Literal["COUNTER_DONE"] = "COUNTER_DONE"


class Edge(_Signal):
    """True for the one scan in which the device changes."""
    op: Literal["EDGE"] = "EDGE"
    direction: Literal["RISING", "FALLING"]

    @property
    def key(self) -> str:
        return f"{self.id}_{self.direction}"


class Constant(_Node):
    op: Literal["CONSTANT"] = "CONSTANT"
    value: bool


class Not(_Node):
    op: Literal["NOT"] = "NOT"
    arg: Expression


class And(_Node):
    op: Literal["AND"] = "AND"
    args: tuple[Expression, ...] = Field(min_length=2)


class Or(_Node):
    op: Literal["OR"] = "OR"
    args: tuple[Expression, ...] = Field(min_length=2)


class Equal(_Node):
    op: Literal["EQUAL"] = "EQUAL"
    left: Expression
    right: Expression


class NotEqual(_Node):
    op: Literal["NOT_EQUAL"] = "NOT_EQUAL"
    left: Expression
    right: Expression


Signal = Union[Device, Memory, StepActive, TimerDone, CounterDone, Edge]
Expression = Annotated[
    Union[Device, Memory, StepActive, TimerDone, CounterDone, Edge, Constant, Not, And, Or, Equal, NotEqual],
    Field(discriminator="op")]
for _model in (Not, And, Or, Equal, NotEqual):
    _model.model_rebuild()

TRUE, FALSE = Constant(value=True), Constant(value=False)
SIGNALS = (Device, Memory, StepActive, TimerDone, CounterDone, Edge)

Literal_ = tuple[Signal, bool]  # a signal and the value it must have
Paths = list[list[Literal_]]  # OR of ANDs


# ── Building ──

def all_of(items: Iterable[Expression]) -> Expression:
    """AND without duplicates. A nested AND stays nested, so its grouping remains visible."""
    args = [a for a in dict.fromkeys(items) if a != TRUE]
    return TRUE if not args else args[0] if len(args) == 1 else And(args=tuple(args))


def any_of(items: Iterable[Expression]) -> Expression:
    args = list(dict.fromkeys(items))
    if not args or TRUE in args:
        return TRUE if args else FALSE
    args = [a for a in args if a != FALSE] or [FALSE]
    return args[0] if len(args) == 1 else Or(args=tuple(args))


def negate(e: Expression) -> Expression:
    return e.arg if isinstance(e, Not) else Constant(value=not e.value) if isinstance(e, Constant) else Not(arg=e)


def literal(signal: Signal, value: bool = True) -> Expression:
    return signal if value else Not(arg=signal)


# ── Reading ──

def children(e: Expression) -> tuple[Expression, ...]:
    if isinstance(e, (And, Or)):
        return e.args
    if isinstance(e, Not):
        return (e.arg,)
    return (e.left, e.right) if isinstance(e, (Equal, NotEqual)) else ()


def signals(e: Expression) -> Iterator[Signal]:
    if isinstance(e, SIGNALS):
        yield e
    for child in children(e):
        yield from signals(child)


def variables(*expressions: Expression) -> list[str]:
    return list(dict.fromkeys(s.key for e in expressions for s in signals(e)))


def evaluate(e: Expression, values: Mapping[str, bool]) -> bool:
    """The value of the expression. A signal without a value is an error, never silently off."""
    result = evaluate_partly(e, values)
    if result is None:
        raise KeyError(f"No value for {', '.join(v for v in variables(e) if v not in values)}")
    return result


def evaluate_partly(e: Expression, values: Mapping[str, bool]) -> bool | None:
    """The value of the expression if the given signals already decide it, else None."""
    if isinstance(e, SIGNALS):
        return values.get(e.key)
    if isinstance(e, Constant):
        return e.value
    parts = [evaluate_partly(c, values) for c in children(e)]
    if isinstance(e, And):
        return False if False in parts else None if None in parts else True
    if isinstance(e, Or):
        return True if True in parts else None if None in parts else False
    if None in parts:
        return None
    if isinstance(e, Not):
        return not parts[0]
    return (parts[0] == parts[1]) == isinstance(e, Equal)


def substitute(e: Expression, replacements: Mapping[str, Expression]) -> Expression:
    if isinstance(e, SIGNALS):
        return replacements.get(e.key, e)
    if isinstance(e, (And, Or)):
        return type(e)(args=tuple(substitute(a, replacements) for a in e.args))
    if isinstance(e, Not):
        return Not(arg=substitute(e.arg, replacements))
    if isinstance(e, (Equal, NotEqual)):
        return type(e)(left=substitute(e.left, replacements), right=substitute(e.right, replacements))
    return e


def as_states(e: Expression) -> Expression:
    """With the state after a change in place of the change itself: when a signal comes, its edge comes with it."""
    return substitute(e, {s.key: literal(Device(id=s.id), s.direction == "RISING") for s in signals(e) if isinstance(s, Edge)})


def satisfying_values(e: Expression, given: Mapping[str, bool] | None = None) -> dict[str, bool] | None:
    """Values that make `e` true, or None when it can never be true. Exact: tries undecided signals one by one."""
    values = dict(given or {})
    result = evaluate_partly(e, values)
    if result is not None:
        return values if result else None
    undecided = next(v for v in variables(e) if v not in values)
    for value in (False, True):
        found = satisfying_values(e, {**values, undecided: value})
        if found is not None:
            return found
    return None


def equivalent(a: Expression, b: Expression) -> bool:
    return satisfying_values(NotEqual(left=a, right=b)) is None


# ── Paths (what contacts in series and parallel can express) ──

def paths(e: Expression, value: bool = True) -> Paths:
    """OR of ANDs under which `e` has the given value. Paths that contradict themselves are dropped."""
    if isinstance(e, SIGNALS):
        return [[(e, value)]]
    if isinstance(e, Constant):
        return [[]] if e.value == value else []
    if isinstance(e, Not):
        return paths(e.arg, not value)
    if isinstance(e, (Equal, NotEqual)):
        same = isinstance(e, Equal) == value
        pairs = [(paths(e.left, v), paths(e.right, v == same)) for v in (True, False)]
        return _unique(p for left, right in pairs for p in _series([left, right]))
    parts = [paths(a, value) for a in e.args]
    if isinstance(e, And) == value:
        return _unique(_series(parts))
    return _unique(p for part in parts for p in part)


def _series(parts: list[Paths]) -> Iterator[list[Literal_]]:
    for choice in product(*parts):
        path = list(dict.fromkeys(item for part in choice for item in part))
        if not contradictory(path):
            yield path


def contradictory(path: Iterable[Literal_]) -> bool:
    """Whether the path needs one signal to be on and off at once."""
    path = list(path)
    return any((s, not v) in path for s, v in path)


def _unique(found: Iterable[list[Literal_]]) -> Paths:
    result: Paths = []
    seen: set[frozenset] = set()
    for path in found:
        if frozenset(path) not in seen:
            seen.add(frozenset(path))
            result.append(path)
    return result


def from_paths(alternatives: Paths) -> Expression:
    """The shortest grouping this can find for an OR of ANDs, e.g. START AND (S1 OR S2).

    As long as no signal is used twice, this gives the brackets back that the OR of ANDs was made from.
    """
    if not alternatives:
        return FALSE
    if any(not p for p in alternatives):
        return TRUE
    common = [item for item in alternatives[0] if all(item in p for p in alternatives)]
    rest = _unique([i for i in p if i not in common] for p in alternatives)
    outer = [literal(*item) for item in common]
    if len(rest) == 1 or [] in rest:
        return all_of(outer + [literal(*i) for i in (rest[0] if len(rest) == 1 else [])])
    inner = _comparison(rest) or _grouped(rest)
    return all_of([*outer, *(inner.args if isinstance(inner, And) else [inner])])


def _comparison(alternatives: Paths) -> Expression | None:
    """(A AND B) OR (NOT A AND NOT B) is A = B."""
    if len(alternatives) != 2 or any(len(p) != 2 for p in alternatives):
        return None
    first, second = alternatives
    if {(s, not v) for s, v in first} != set(second):
        return None
    (a, x), (b, y) = first
    return Equal(left=a, right=b) if x == y else NotEqual(left=a, right=b)


def _grouped(alternatives: Paths) -> Expression:
    """(A AND C) OR (A AND D) OR (B AND C) OR (B AND D) is (A OR B) AND (C OR D), at any depth."""
    items = list(dict.fromkeys(i for p in alternatives for i in p))
    # Signals that never occur together belong to one bracket. The brackets are joined by AND if every
    # combination of them is there.
    brackets = _clusters(items, lambda a, b: not any(a in p and b in p for p in alternatives))
    parts = [_unique([i for i in p if i in bracket] for p in alternatives) for bracket in brackets]
    if len(parts) > 1 and prod(map(len, parts)) == len(alternatives):
        return all_of(map(from_paths, parts))
    # Alternatives without a common signal can be grouped on their own.
    separate = _clusters(alternatives, lambda p, q: any(i in q for i in p))
    if len(separate) > 1:
        parts = [from_paths(group) for group in separate]
        return any_of(e for part in parts for e in (part.args if isinstance(part, Or) else [part]))
    return any_of(all_of(literal(*i) for i in p) for p in alternatives)


def _clusters(items: list, linked: Callable[..., bool]) -> list[list]:
    """The items split into groups without links between them, everything in its original order."""
    clusters: list[list[int]] = []
    for i, item in enumerate(items):
        near = [c for c in clusters if any(linked(item, items[j]) for j in c)]
        clusters = [c for c in clusters if c not in near] + [sorted(sum(near, [i]))]
    return [[items[i] for i in c] for c in sorted(clusters)]


# ── Text ──

_SUFFIX = {"TIMER_DONE": ".DONE", "COUNTER_DONE": ".DONE"}


def to_text(e: Expression, inside: str = "") -> str:
    if isinstance(e, Edge):
        return f"{e.direction}({e.id})"
    if isinstance(e, SIGNALS):
        return e.id + _SUFFIX.get(e.op, "")
    if isinstance(e, Constant):
        return "TRUE" if e.value else "FALSE"
    if isinstance(e, Not):
        return "NOT " + to_text(e.arg, "NOT")
    if isinstance(e, (Equal, NotEqual)):
        text = f"{to_text(e.left, e.op)} {'=' if isinstance(e, Equal) else '<>'} {to_text(e.right, e.op)}"
    else:
        text = f" {e.op} ".join(to_text(a, e.op) for a in e.args)
    return f"({text})" if inside and inside != e.op else text
