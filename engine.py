import time
from collections.abc import Generator
from pathlib import Path
from typing import Any

from .environment import Environment, demo
from .evaluation import evaluate, is_open
from .models import Config, Finding, Metrics, Observation, Scenario
from .paths import truth_paths
from .sensors import SensorArray
from .storage import Memory
from .strategies import Strategy, create

Result = tuple[Environment, list[Finding], list[Metrics], int]


class Engine:
    def __init__(self, config: Config, database: Path, scenario: Path | Scenario | None = None):
        self.config = config
        self.database = database
        self.scenario = scenario

    def _environment(self) -> Environment:
        if self.scenario is None:
            return demo(self.config)
        if isinstance(self.scenario, Scenario):
            return Environment(self.scenario, self.config)
        return Environment.from_json(self.scenario, self.config)

    def stream(self) -> Generator[tuple[str, Any], None, None]:
        memory = Memory(self.database)
        try:
            environment = self._environment()
            strategy = create(environment, self.config, memory.prior())
            started = time.perf_counter()
            observations: list[Observation] = []
            for step, positions, events, collected in strategy.explore(self.config.steps):
                observations = collected
                yield "frame", self._frame(environment, strategy, step, positions, events)
            findings = strategy.findings()
            elapsed = time.perf_counter() - started
            metrics = evaluate(environment, findings, elapsed, strategy.expanded, self.config)
            episode = memory.save(self.config.seed, environment.epoch, observations, metrics, self.config)
            yield "complete", (environment, findings, metrics, episode)
        finally:
            memory.close()

    def _frame(
        self, environment: Environment, strategy: Strategy, step: int, positions: list[str], events: list[str]
    ) -> dict[str, Any]:
        findings = strategy.findings()
        nodes = []
        for name, attributes in environment.graph.nodes(data=True):
            node = attributes["data"]
            nodes.append((name, node.x, node.y, node.z, node.target, node.active))
        edges = []
        passable = []
        for source, destination, attributes in environment.graph.edges(data=True):
            edge = attributes["data"]
            edges.append((source, destination, edge.active, edge.relation.value))
            passable.append(environment.allowed(source, destination, edge.relation))
        return {
            "step": step + 1,
            "total": self.config.steps,
            "epoch": environment.epoch,
            "nodes": nodes,
            "edges": edges,
            "passable": passable,
            "faulty": sorted(SensorArray.from_config(self.config).faulty),
            "agents": positions,
            "events": events[-60:],
            "paths": [finding.model_dump(mode="json") for finding in findings],
            "real": [is_open(environment, tuple(finding.path)) for finding in findings],
            "real_paths": len(truth_paths(environment, self.config.max_paths)),
            "expanded": strategy.expanded,
            **strategy.telemetry(),
        }

    def run(self) -> Result | None:
        result = None
        for kind, payload in self.stream():
            if kind == "complete":
                result = payload
        return result
