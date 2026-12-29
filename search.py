import heapq
import math
from collections.abc import Collection, Iterable, Iterator, Mapping
from typing import NamedTuple

import networkx as nx

from .models import Relation

MAX_HOPS = 12


class Link(NamedTuple):
    destination: str
    relation: Relation
    probability: float


class Route(NamedTuple):
    path: tuple[str, ...]
    relations: tuple[Relation, ...]
    probability: float


def strongest_links(edges: Iterable[tuple[str, str, Relation, float]]) -> dict[str, list[Link]]:
    best: dict[tuple[str, str], Link] = {}
    for source, destination, relation, probability in edges:
        current = best.get((source, destination))
        if current is None or probability > current.probability:
            best[(source, destination)] = Link(destination, relation, probability)
    adjacency: dict[str, list[Link]] = {}
    for (source, _), link in best.items():
        adjacency.setdefault(source, []).append(link)
    return adjacency


def probable_routes(
    adjacency: Mapping[str, list[Link]],
    start: str,
    targets: Collection[str],
    threshold: float,
    limit: int,
    budget: int,
) -> tuple[list[Route], int]:
    routes: list[Route] = []
    expanded = 0
    queue: list[tuple[float, tuple[str, ...], tuple[Relation, ...]]] = [(-1.0, (start,), ())]
    while queue and expanded < budget and len(routes) < limit:
        negative, path, relations = heapq.heappop(queue)
        expanded += 1
        node = path[-1]
        if node in targets and len(path) > 1:
            routes.append(Route(path, relations, -negative))
        if len(path) > MAX_HOPS:
            continue
        for link in adjacency.get(node, ()):
            probability = -negative * link.probability
            if probability >= threshold and link.destination not in path:
                heapq.heappush(queue, (-probability, (*path, link.destination), (*relations, link.relation)))
    return routes, expanded


def simple_routes(graph: nx.DiGraph, start: str, target: str, limit: int, budget: int) -> Iterator[tuple[str, ...]]:
    remaining = nx.single_source_shortest_path_length(graph.reverse(copy=False), target)
    if start not in remaining or start == target:
        return
    path = [start]
    visited = {start}
    stack = [iter(graph.successors(start))]
    yielded = 0
    while stack and yielded < limit and budget > 0:
        node = next(stack[-1], None)
        if node is None:
            stack.pop()
            visited.discard(path.pop())
            continue
        budget -= 1
        if node in visited or remaining.get(node, math.inf) + len(path) > MAX_HOPS:
            continue
        if node == target:
            yielded += 1
            yield (*path, node)
            continue
        path.append(node)
        visited.add(node)
        stack.append(iter(graph.successors(node)))
