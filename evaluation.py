import csv
import io
import time
from pathlib import Path

import networkx as nx

from .environment import Environment
from .models import Config, Finding, Metrics
from .paths import truth_paths


def is_open(environment: Environment, path: tuple[str, ...]) -> bool:
    return all(environment.allowed(source, destination) for source, destination in zip(path, path[1:], strict=False))


def score(environment: Environment, found: set[tuple[str, ...]], limit: int) -> tuple[float, float, int]:
    truth = truth_paths(environment, limit)
    correct = sum(is_open(environment, path) for path in found)
    coverage = min(1.0, correct / len(truth)) if truth else 0.0
    false_rate = (len(found) - correct) / len(found) if found else 0.0
    return coverage, false_rate, len(truth)


def evaluate(
    environment: Environment, findings: list[Finding], elapsed: float, expanded: int, config: Config
) -> list[Metrics]:
    found = {tuple(finding.path) for finding in findings}
    output = [_metrics("agents", environment, found, elapsed, expanded, config)]
    graph = environment.traversable()
    started = time.perf_counter()
    parents = {child: parent for parent, child in nx.bfs_edges(graph, environment.start)}
    results = set()
    for target in environment.targets() & parents.keys():
        path = [target]
        while path[-1] != environment.start:
            path.append(parents[path[-1]])
        results.add(tuple(reversed(path)))
    output.append(
        _metrics("bfs", environment, results, time.perf_counter() - started, len(parents) + 1, config)
    )
    started = time.perf_counter()
    routes = nx.single_source_shortest_path(graph, environment.start)
    results = {tuple(routes[target]) for target in environment.targets() if target in routes}
    output.append(
        _metrics("shortest_path", environment, results, time.perf_counter() - started, len(routes), config)
    )
    return output


def _metrics(
    method: str,
    environment: Environment,
    found: set[tuple[str, ...]],
    elapsed: float,
    expanded: int,
    config: Config,
) -> Metrics:
    coverage, false_rate, truth = score(environment, found, config.max_paths)
    return Metrics(
        method=method,
        coverage=coverage,
        false_positive_rate=false_rate,
        wall_seconds=elapsed,
        nodes_expanded=expanded,
        findings=len(found),
        ground_truth_paths=truth,
    )


def render_csv(metrics: list[Metrics]) -> str:
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(Metrics.model_fields))
    writer.writeheader()
    writer.writerows(metric.model_dump() for metric in metrics)
    return stream.getvalue()


def export_csv(path: Path, metrics: list[Metrics]) -> None:
    path.write_text(render_csv(metrics), encoding="utf-8", newline="")
