"""Relationship graph: structured representation of operation dependencies."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class RelType(str, Enum):
    SEQUENTIAL = "sequential"
    TEMPORAL = "temporal"
    CONDITIONAL = "conditional"
    CONCURRENT = "concurrent"
    DEPENDENCY = "dependency"
    TERMINATION = "termination"
    RESET = "reset"
    NEGATION = "negation"


@dataclass
class RelationshipEdge:
    source: str
    target: str
    rel_type: RelType
    trigger: str = ""
    timing: float | None = None
    contact_type: str = "NO"
    description: str = ""


@dataclass
class GraphIssue:
    severity: str  # "error", "warning", "info"
    message: str
    nodes: list[str] = field(default_factory=list)


@dataclass
class RelationshipGraph:
    nodes: list[str] = field(default_factory=list)
    edges: list[RelationshipEdge] = field(default_factory=list)
    issues: list[GraphIssue] = field(default_factory=list)

    def add_node(self, name: str) -> None:
        if name not in self.nodes:
            self.nodes.append(name)

    def add_edge(self, edge: RelationshipEdge) -> None:
        self.add_node(edge.source)
        self.add_node(edge.target)
        self.edges.append(edge)

    def get_edges_from(self, source: str) -> list[RelationshipEdge]:
        return [e for e in self.edges if e.source == source]

    def get_edges_to(self, target: str) -> list[RelationshipEdge]:
        return [e for e in self.edges if e.target == target]

    def validate(self) -> list[GraphIssue]:
        issues: list[GraphIssue] = []
        issues.extend(self._check_unconnected())
        issues.extend(self._check_cycles())
        issues.extend(self._check_conflicts())
        self.issues = issues
        return issues

    def _check_unconnected(self) -> list[GraphIssue]:
        issues: list[GraphIssue] = []
        connected = set()
        for e in self.edges:
            connected.add(e.source)
            connected.add(e.target)
        for node in self.nodes:
            if node not in connected and len(self.nodes) > 1:
                issues.append(GraphIssue(
                    severity="warning",
                    message=f"Operation '{node}' has no relationships to other operations.",
                    nodes=[node],
                ))
        return issues

    def _check_cycles(self) -> list[GraphIssue]:
        issues: list[GraphIssue] = []
        adj: dict[str, list[str]] = {n: [] for n in self.nodes}
        latch_edges: set[tuple[str, str]] = set()
        for e in self.edges:
            if e.rel_type in (RelType.CONCURRENT, RelType.TERMINATION):
                continue
            adj.setdefault(e.source, []).append(e.target)
            if e.rel_type == RelType.DEPENDENCY and e.contact_type == "NO":
                latch_edges.add((e.source, e.target))

        WHITE, GRAY, BLACK = 0, 1, 2
        color = {n: WHITE for n in self.nodes}
        path: list[str] = []

        def dfs(u: str) -> bool:
            color[u] = GRAY
            path.append(u)
            for v in adj.get(u, []):
                if color[v] == GRAY:
                    cycle_start = path.index(v)
                    cycle = path[cycle_start:]
                    if not _is_latch_cycle(cycle, latch_edges):
                        issues.append(GraphIssue(
                            severity="warning",
                            message=f"Circular dependency detected: {' → '.join(cycle + [cycle[0]])}",
                            nodes=list(cycle),
                        ))
                    return False
                if color[v] == WHITE:
                    dfs(v)
            path.pop()
            color[u] = BLACK
            return True

        for n in self.nodes:
            if color[n] == WHITE:
                dfs(n)

        return issues

    def _check_conflicts(self) -> list[GraphIssue]:
        issues: list[GraphIssue] = []
        targets: dict[str, list[RelationshipEdge]] = {}
        for e in self.edges:
            targets.setdefault(e.target, []).append(e)

        for target, edges in targets.items():
            start_edges = [e for e in edges
                           if e.rel_type in (RelType.SEQUENTIAL, RelType.TEMPORAL, RelType.CONDITIONAL)]
            term_edges = [e for e in edges if e.rel_type == RelType.TERMINATION]

            for se in start_edges:
                for te in term_edges:
                    if se.timing is not None and te.timing is not None:
                        if se.timing > 0 and te.timing > 0:
                            issues.append(GraphIssue(
                                severity="warning",
                                message=f"Potential conflict for '{target}': "
                                        f"activated after {se.timing}s but terminated after {te.timing}s.",
                                nodes=[target, se.source, te.source],
                            ))
        return issues

    def to_dict(self) -> dict:
        return {
            "nodes": self.nodes,
            "edges": [
                {
                    "source": e.source,
                    "target": e.target,
                    "type": e.rel_type.value,
                    "trigger": e.trigger,
                    "timing": e.timing,
                    "contact_type": e.contact_type,
                    "description": e.description,
                }
                for e in self.edges
            ],
            "issues": [
                {"severity": i.severity, "message": i.message, "nodes": i.nodes}
                for i in self.issues
            ],
        }


def _is_latch_cycle(cycle: list[str], latch_edges: set[tuple[str, str]]) -> bool:
    for i in range(len(cycle)):
        src = cycle[i]
        tgt = cycle[(i + 1) % len(cycle)]
        if (src, tgt) in latch_edges:
            return True
    return False
