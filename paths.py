from typing import Protocol

from .environment import Environment
from .models import Finding, Relation
from .search import probable_routes, simple_routes, strongest_links

SEARCH_BUDGET = 20_000


class BeliefSource(Protocol):
    def probability(self, key: tuple[str, str, Relation]) -> float: ...

    def supporters(self, key: tuple[str, str, Relation]) -> int: ...


class PathAnalyzer:
    def __init__(self, environment: Environment, beliefs: BeliefSource, quorum: int = 2, oracle: bool = True):
        self.environment = environment
        self.beliefs = beliefs
        self.quorum = quorum
        self.oracle = oracle
        self.expanded = 0

    def candidates(self, threshold: float, max_paths: int) -> list[Finding]:
        env = self.environment
        edges = []
        for u, v, data in env.graph.edges(data=True):
            key = (u, v, data["data"].relation)
            probability = self.beliefs.probability(key)
            if probability < threshold or self.beliefs.supporters(key) < self.quorum:
                continue
            if self.oracle and not env.allowed(*key):
                continue
            edges.append((*key, probability))
        targets = env.targets()
        routes, expanded = probable_routes(
            strongest_links(edges), env.start, targets, threshold, max_paths, SEARCH_BUDGET
        )
        self.expanded += expanded
        return [
            Finding(path=list(route.path), confidence=route.probability, verified=self.oracle) for route in routes
        ]


def truth_paths(environment: Environment, limit: int) -> set[tuple[str, ...]]:
    graph = environment.traversable()
    paths: set[tuple[str, ...]] = set()
    for target in sorted(environment.targets()):
        paths.update(simple_routes(graph, environment.start, target, limit - len(paths), SEARCH_BUDGET * 10))
        if len(paths) >= limit:
            break
    return paths
