"""Read how the conditions in a phrase are grouped: 'START and either S1 or S2 is active'.

Grouping comes only from evidence in the sentence: brackets, words such as either, both,
neither and unless, a verb shared by several devices, or a repeated 'when'. If AND and OR
are mixed without such evidence, both readings are returned instead of picking one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from itertools import combinations

from .expressions import Device, Equal, Expression, Not, NotEqual, all_of, any_of, equivalent, negate


@dataclass
class Item:
    """One device named in the condition. `closes` marks a verb of its own ('Sensor 1 is active')."""
    key: str
    start: int
    end: int
    closes: bool
    not_together: bool = False  # "A and B are not both active"


@dataclass
class Reading:
    expression: Expression
    others: list[Expression] = field(default_factory=list)  # other readings that behave differently
    notes: list[str] = field(default_factory=list)  # what the reading had to assume


_NUMBERS = {w: i for i, w in enumerate(("zero", "one", "two", "three", "four", "five", "six"))}
_COUNT = (r"(?:(?P<limit>at\s+least|at\s+most|no\s+more\s+than|more\s+than|fewer\s+than|less\s+than|exactly|only|just|any)\s+)?"
          rf"(?P<count>{'|'.join(_NUMBERS)}|\d+)\s+(?:out\s+)?of")
_WORDS = [
    ("OPEN", r"\("), ("CLOSE", r"\)"),
    ("BUT_NOT_BOTH", r"but\s+not\s+(?:both|together)(?:\s+of\s+them)?"),
    ("NOT_EQUAL", r"(?:is\s+|are\s+)?(?:not\s+equal\s+to|not\s+the\s+same\s+as|different\s+(?:from|to))"
                  r"|differs?\s+from|does\s+not\s+(?:equal|match)"),
    ("EQUAL", r"(?:is\s+|are\s+)?(?:equal\s+to|the\s+same\s+as)|equals|matches"),
    ("ONE_OF", r"(?:only|exactly|just)\s+one(?:\s+of)?"),
    ("ANY_OF", r"(?:at\s+least\s+one|one\s+or\s+more|any(?:\s+one)?|one|either)\s+of"),
    ("COUNTED", _COUNT),
    ("MIN_COUNT", rf"(?P<minimum>{'|'.join(_NUMBERS)}|\d+)\s+or\s+more(?:\s+of)?"),
    ("NOT_ALL", r"not\s+(?:both|all)(?:\s+of)?"),
    ("ANY", r"any"),
    ("NONE_OF", r"(?:none|neither)\s+of"),
    ("ALL_OF", r"(?:all|each|both)(?:\s+(?:two|three|four))?\s+of|all(?:\s+(?:two|three|four|five|six)(?!\s+of))?"),
    ("UNLESS", r"unless|except\s+(?:when|if)|(?:but\s+)?(?:never|not)\s+(?:when|if|while)"),
    ("NEITHER", r"neither"), ("EITHER", r"either"), ("BOTH", r"both"),
    ("NOT_ANY", r"but\s+not(?!\s+(?:both|together|when|if))"),
    ("ALSO", r"and\s+also\s+(?:when(?:ever)?|if)"), ("NOR", r"nor"), ("OR", r"or"), ("AND", r"and|but"), ("NOT", r"not|without|no"), ("COMMA", r","),
    ("CLAUSE", r"when(?:ever)?|if|once|provided(?:\s+that)?|given\s+that|as\s+soon\s+as|while"),
]
_TOKEN = re.compile("|".join(rf"(?P<{name}>{p})" if name in ("OPEN", "CLOSE", "COMMA") else rf"\b(?P<{name}>{p})(?![a-z])"
                             for name, p in _WORDS))
_QUANTIFIERS = {"ONE_OF", "NOT_ALL", "ANY_OF", "ANY", "NONE_OF", "ALL_OF", "NEITHER"}
_NAMELESS = re.compile(r"\(\?P<\w+>")
# What may stand between two devices that belong to one condition phrase.
LINK = re.compile("(?:\\s|" + "|".join(
    _NAMELESS.sub("(?:", p) for name, p in _WORDS if name not in ("CLAUSE", "UNLESS", "ALSO")) + r"|the\b|an?\b|that\b)*")
# Words in front of the first device that already belong to the condition: "neither", "at least two of", "(".
LEADING = (r"(?:(?:" + "|".join(_NAMELESS.sub("(?:", p) for name, p in _WORDS if name in _QUANTIFIERS | {
    "COUNTED", "MIN_COUNT", "EITHER", "BOTH", "NOT"}) + r")\s+|\(\s*)")
COMPARISON = re.compile("|".join(rf"\s+(?:{p})\b" for name, p in _WORDS if name in ("EQUAL", "NOT_EQUAL")))

_SAME = re.compile(r"\s+(?:are|have|is)?\s*(?:both\s+)?(?:in\s+)?(?:the\s+same(?:\s+(?:state|value))?|equal|identical)\b"
                   r"|\s+(?:match|agree)\b")
_DIFFERENT = re.compile(
    r"\s+(?:are|have|is)?\s*(?:in\s+)?(?:not\s+(?:in\s+)?(?:the\s+same(?:\s+(?:state|value))?|equal)"
    r"|(?:different|opposite)(?:\s+(?:states?|values?))?)\b|\s+(?:differ|disagree|do\s+not\s+(?:match|agree))\b")


def compares(text: str, end: int) -> tuple[bool, int] | None:
    """'... are in the same state' after the last device: (equal, where the phrase ends)."""
    for equal, pattern in ((False, _DIFFERENT), (True, _SAME)):
        m = pattern.match(text, end)
        if m:
            return equal, m.end()
    return None


def words(text: str, start: int, end: int) -> list[re.Match]:
    """The words of this part that the grammar understands."""
    return list(_TOKEN.finditer(text, start, min(end, len(text))))


def quantity(text: str) -> re.Match | None:
    """'at least two of the three doors ...': a number of devices, in words that are not next to the devices."""
    return next((m for m in _TOKEN.finditer(text) if m.lastgroup in _QUANTIFIERS | {"COUNTED", "MIN_COUNT", "EITHER"}
                 or m.group("COUNTED") or m.group("MIN_COUNT")), None)


def leftover(text: str) -> str:
    """What remains of the words between two devices once everything the grammar understands is taken out."""
    return re.sub(r"\s+", " ", _TOKEN.sub(" ", text)).strip()


def tokens(text: str) -> list[str]:
    return [_count_token(m) if m.group("COUNTED") or m.group("MIN_COUNT") else m.lastgroup
            for m in _TOKEN.finditer(text)]


def _count_token(m: re.Match) -> str:
    """'at least two of' as 'COUNT 2 -': the smallest and largest number of devices, '-' meaning no limit."""
    word = m.group("count") or m.group("minimum")
    n = _NUMBERS[word] if word in _NUMBERS else int(word)
    limit = "at least" if m.group("minimum") else re.sub(r"\s+", " ", m.group("limit") or "")
    low, high = {"at most": (0, n), "no more than": (0, n), "more than": (n + 1, "-"), "fewer than": (0, n - 1),
                 "less than": (0, n - 1), "exactly": (n, n), "only": (n, n), "just": (n, n)}.get(limit, (n, "-"))
    return f"COUNT {low} {high}" + ("" if limit else " assumed")


@dataclass
class _Part:
    """A condition or finished group, and the words in front of it."""
    node: Expression
    before: list[str]
    closes: bool = False
    not_together: bool = False


def read(text: str, start: int, items: list[Item], end: int) -> Reading:
    """`text[start:end]` holds the phrase, `items` the devices in it from left to right."""
    parts: list[_Part] = []
    position = start
    for item in items:
        parts.append(_Part(Device(id=item.key), tokens(text[position:item.start]), item.closes, item.not_together))
        position = item.end
    after = tokens(text[position:end])
    comparison = compares(text, position) if len(items) >= 2 else None
    # "when A, and also when B" may ask for both or name a second case.
    separate = _also_as(parts, "OR") if any("ALSO" in p.before for p in parts) else []
    parts = _also_as(parts, "AND")
    reader = _Reader()
    expression = reader.phrase(parts, after, comparison[0] if comparison else None)
    alternatives = reader.alternatives(parts, after, comparison)
    if separate:
        alternatives.append(_Reader().phrase(separate, after, comparison[0] if comparison else None))
    others = [o for o in dict.fromkeys(alternatives) if not equivalent(o, expression)]
    return Reading(expression, others, reader.notes)


def _also_as(parts: list[_Part], joint: str) -> list[_Part]:
    return [replace(p, before=[x for t in p.before for x in ([joint, "CLAUSE"] if t == "ALSO" else [t])]) for p in parts]


class _Reader:
    def __init__(self, or_first: bool = False, wide_not: bool = False):
        self.or_first = or_first  # which operator binds first where the sentence does not say it
        self.wide_not = wide_not  # whether 'not S1 or S2' excludes both
        self.ambiguous = False
        self.notes: list[str] = []

    def alternatives(self, parts: list[_Part], after: list[str], comparison) -> list[Expression]:
        if not self.ambiguous:
            return []
        return [_Reader(*options).phrase(parts, after, comparison[0] if comparison else None)
                for options in ((True, False), (False, True), (True, True))]

    # -- weakest first -------------------------------------------------

    def phrase(self, parts: list[_Part], after: list[str], equal: bool | None = None) -> Expression:
        parts, after = self._brackets(parts, after)
        for i, p in enumerate(parts):
            if "UNLESS" in p.before:
                # "unless S1 or S2 is active" excludes the whole group, up to the next 'unless' or 'when'.
                end = next((j for j in range(i + 1, len(parts)) if "UNLESS" in parts[j].before
                            or "CLAUSE" in parts[j].before and not {"AND", "OR"} & set(parts[j].before)), len(parts))
                first = _Part(p.node, p.before[p.before.index("UNLESS") + 1:], p.closes, p.not_together)
                conditions = [self.phrase(parts[:i], [])] if i else []
                conditions.append(negate(self.phrase([first, *parts[i + 1:end]], after if end == len(parts) else [])))
                if end < len(parts):
                    conditions.append(self.phrase(parts[end:], after, equal))
                return all_of(conditions)
        clauses = self._split(parts, lambda b: "CLAUSE" in b)
        if len(clauses) > 1:
            return self._join([(self.clause(c, after if c is clauses[-1] else [], None), _joint(c[0].before))
                               for c in clauses])
        return self.clause(parts, after, equal)

    def _brackets(self, parts: list[_Part], after: list[str]) -> tuple[list[_Part], list[str]]:
        opens = [i for i, p in enumerate(parts) if "OPEN" in p.before]
        if not opens:
            return parts, after
        i = opens[-1]  # an innermost bracket
        close = next((j for j in range(i + 1, len(parts)) if "CLOSE" in parts[j].before), None)
        inside, rest = parts[i:close] if close else parts[i:], parts[close:] if close else []
        at = len(parts[i].before) - 1 - parts[i].before[::-1].index("OPEN")
        first = _Part(inside[0].node, inside[0].before[at + 1:], inside[0].closes, inside[0].not_together)
        group = _Part(self.phrase([first, *inside[1:]], []), parts[i].before[:at], True)
        if rest:
            before = list(rest[0].before)
            before.remove("CLOSE")
            rest = [_Part(rest[0].node, before, rest[0].closes, rest[0].not_together), *rest[1:]]
        elif "CLOSE" in after:
            after = after[after.index("CLOSE") + 1:]
        return self._brackets([*parts[:i], group, *rest], after)

    @staticmethod
    def _split(parts: list[_Part], starts_new) -> list[list[_Part]]:
        groups: list[list[_Part]] = []
        for i, p in enumerate(parts):
            if i == 0 or starts_new(p.before):
                groups.append([])
            groups[-1].append(p)
        return groups

    # -- one clause ----------------------------------------------------

    def clause(self, parts: list[_Part], after: list[str], equal: bool | None) -> Expression:
        if equal is not None and len(parts) >= 2:
            pair = parts[-2:]
            compared = (Equal if equal else NotEqual)(left=pair[0].node, right=pair[1].node)
            parts = [*parts[:-2], _Part(compared, pair[0].before, True)]
        parts = self._comparisons(parts)
        groups: list[_Part] = []
        for shared in self._sharing_a_verb(parts):
            groups += self._quantified(shared, after if shared[-1] is parts[-1] else [])
        groups = self._either_clauses(groups)
        by_comma = self._split(groups, lambda b: "COMMA" in b and _joint(b) != "COMMA")
        kinds = {_joint(p.before) for p in groups[1:]} - {"COMMA"}
        if len(kinds) > 1 and 1 < len(by_comma) < len(groups):
            self.notes.append("The comma was read as separating the conditions into groups.")
            return self._join([(self._join([(p.node, _joint(p.before)) for p in g]), _joint(g[0].before))
                               for g in by_comma])
        return self._join([(p.node, _joint(p.before)) for p in groups])

    def _either_clauses(self, groups: list[_Part]) -> list[_Part]:
        """'... and either S2 is off or S3 is on': 'either' reaches over the verb to its 'or'."""
        i = next((i for i, p in enumerate(groups[:-1]) if "EITHER" in p.before and _joint(groups[i + 1].before) == "OR"), None)
        if i is None:
            return groups
        end = i + 2
        while end < len(groups) and _joint(groups[end].before) == "OR":
            end += 1
        if end < len(groups):
            return groups  # "either S1 is on or S2 is on and S3 is on" stays open
        return [*groups[:i], _Part(any_of(p.node for p in groups[i:end]), groups[i].before, True)]

    @staticmethod
    def _comparisons(parts: list[_Part]) -> list[_Part]:
        """'Sensor 1 equals Sensor 2'."""
        result: list[_Part] = []
        for p in parts:
            kind = Equal if "EQUAL" in p.before else NotEqual if "NOT_EQUAL" in p.before else None
            if kind and result:
                left = result.pop()
                result.append(_Part(kind(left=left.node, right=p.node), left.before, True))
            else:
                result.append(p)
        return result

    def _sharing_a_verb(self, parts: list[_Part]) -> list[list[_Part]]:
        """'START is pressed | and S1 or S2 is active': devices up to a verb belong together."""
        groups: list[list[_Part]] = [[]]
        for p in parts:
            groups[-1].append(p)
            if p.closes:
                groups.append([])
        groups = [g for g in groups if g]
        if len(groups) > 1 and not groups[-1][-1].closes and not {"NOT_ANY", "NEITHER"} & set(groups[-1][0].before):
            # "S1 is active and S2 or S3": no verb closes the last group, so nothing holds it together.
            groups[-1:] = [[p] for p in groups[-1]]
        return groups

    def _quantified(self, parts: list[_Part], after: list[str]) -> list[_Part]:
        """Apply words such as 'neither' or 'any of' to the devices they cover."""
        excluded = next((i for i, p in enumerate(parts) if i > 1 and "NOT_ANY" in p.before), None)
        if excluded:
            # "S1 or S2 but not S3 is active": what is excluded limits everything before it.
            before = self._quantified(parts[:excluded], [])
            whole = self._join([(p.node, _joint(p.before)) for p in before])
            parts = [_Part(whole, []), *parts[excluded:]]
        at, word = next(((i, t) for i, p in enumerate(parts) for t in p.before
                         if t in _QUANTIFIERS or t.startswith("COUNT")), (None, ""))
        if at is not None and (at > 0 or len(parts) > 1):
            end, joint = at + 1, "COMMA"
            while end < len(parts):
                following = _joint(parts[end].before)
                if "COMMA" not in (joint, following) and following != joint:
                    break  # "any of A, B or C and D": the list ends where 'or' changes to 'and'
                joint = joint if following == "COMMA" else following
                end += 1
            nodes = [p.node for p in parts[at:end]]
            if word.endswith("assumed"):
                self.notes.append(f"'{word.split()[1]} of' was read as at least {word.split()[1]}.")
            group = {
                "NEITHER": lambda: negate(any_of(nodes)), "NONE_OF": lambda: negate(any_of(nodes)),
                "ANY_OF": lambda: any_of(nodes), "ANY": lambda: any_of(nodes), "ALL_OF": lambda: all_of(nodes),
                "NOT_ALL": lambda: negate(all_of(nodes)), "ONE_OF": lambda: _count(nodes, 1, 1),
            }.get(word, lambda: _count(nodes, *(int(n) if n.isdigit() else len(nodes) for n in word.split()[1:3])))()
            # The quantifier has done its work; words such as AND in front of it still join the group to the others.
            before = [t for t in parts[at].before if t != word]
            rest = self._quantified(parts[end:], after) if end < len(parts) else []
            return self._quantified(parts[:at], []) + [_Part(group, before, True)] + rest
        if parts and parts[-1].not_together:
            return [_Part(negate(all_of(p.node for p in parts)), parts[0].before, True)]

        if "BUT_NOT_BOTH" in after and len(parts) >= 2:
            pair = _count([p.node for p in parts[-2:]], 1, 1)
            return self._quantified(parts[:-2], []) + [_Part(pair, parts[-2].before, True)]
        parts = self._negated(parts)
        for word, joint, build in (("BOTH", "AND", all_of), ("EITHER", "OR", any_of)):
            i = next((i for i, p in enumerate(parts) if word in p.before), None)
            if i is None:
                continue
            j = i + 1
            while j < len(parts) and _joint(parts[j].before) in (joint, "COMMA"):
                j += 1
                if word == "BOTH" and _joint(parts[j - 1].before) == joint:
                    break
            if j > i + 1:
                group = _Part(build(p.node for p in parts[i:j]), parts[i].before, parts[j - 1].closes)
                parts = [*parts[:i], group, *parts[j:]]
        if len(parts) > 1:
            joined = self._join([(p.node, _joint(p.before)) for p in parts])
            return [_Part(joined, parts[0].before, parts[-1].closes)] if parts[-1].closes else parts
        return parts

    def _negated(self, parts: list[_Part]) -> list[_Part]:
        result: list[_Part] = []
        i = 0
        while i < len(parts):
            p, end = parts[i], i + 1
            if {"NOT", "NOT_ANY"} & set(p.before):
                while end < len(parts) and _joint(parts[end].before) == "OR" and "NOT" not in parts[end].before:
                    end += 1
                following = parts[end] if end == i + 1 and end < len(parts) else None
                if "NOT_ANY" in p.before and following and _joint(following.before) == "AND" \
                        and not {"NOT", "NOT_ANY"} & set(following.before):
                    self.ambiguous = True  # "S1 but not S2 and S3": is S3 wanted or excluded too?
                    end += self.wide_not
                elif end > i + 1 and "NOT_ANY" not in p.before:
                    self.ambiguous = True  # "not S1 or S2 is active"
                    end = end if self.wide_not else i + 1
                # "S1 but not S2 or S3": neither of them
                p = _Part(negate(any_of(x.node for x in parts[i:end])), p.before, parts[end - 1].closes)
            result.append(p)
            i = end
        return result

    def _join(self, nodes: list[tuple[Expression, str]]) -> Expression:
        """Combine conditions that stand side by side. The joint belongs to the condition after it."""
        joints = [joint for _, joint in nodes]
        for i in range(len(joints) - 1, 0, -1):
            if joints[i] == "COMMA":  # "A, B or C": the comma means what follows it means
                joints[i] = joints[i + 1] if i + 1 < len(joints) else "AND"
        kinds = set(joints[1:])
        items = [n for n, _ in nodes]
        if len(kinds) <= 1:
            return any_of(items) if kinds == {"OR"} else all_of(items)
        self.ambiguous = True
        strong, weak, inner, outer = ("OR", "AND", any_of, all_of) if self.or_first else ("AND", "OR", all_of, any_of)
        groups = [[items[0]]]
        for item, joint in zip(items[1:], joints[1:]):
            groups[-1].append(item) if joint == strong else groups.append([item])
        return outer(inner(g) for g in groups)


def _joint(before: list[str]) -> str:
    if "OR" in before or "NOR" in before:
        return "OR"
    return "AND" if {"AND", "NOT_ANY"} & set(before) or "COMMA" not in before else "COMMA"


def _count(nodes: list[Expression], low: int, high: int) -> Expression:
    """At least `low` and at most `high` of the nodes are true."""
    if len(nodes) == 2 and low == high == 1:
        return NotEqual(left=nodes[0], right=nodes[1])
    enough = any_of(all_of(some) for some in combinations(nodes, low))
    return all_of([enough, *(Not(arg=all_of(some)) for some in combinations(nodes, high + 1))])
