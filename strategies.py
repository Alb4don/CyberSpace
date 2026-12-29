from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, Protocol

from .agents import Coordinator
from .beliefs import Beliefs
from .cooperative import CooperativeStrategy
from .environment import Environment
from .models import Config, Finding, Observation, Verification
from .paths import PathAnalyzer

Step = tuple[int, list[str], list[str], list[Observation]]


class Strategy(Protocol):
    @property
    def expanded(self) -> int: ...

    def explore(self, steps: int) -> Iterator[Step]: ...

    def findings(self) -> list[Finding]: ...

    def telemetry(self) -> dict[str, Any]: ...


Factory = Callable[[Environment, Config, float], Strategy]


@dataclass(frozen=True, slots=True)
class StrategyInfo:
    name: str
    title: str
    summary: str
    factory: Factory


class IndependentStrategy:
    def __init__(self, environment: Environment, config: Config, prior: float):
        self._environment = environment
        self._config = config
        self._beliefs = Beliefs(prior)
        self._coordinator = Coordinator.from_config(environment, self._beliefs, config)
        self._searched = 0

    @property
    def expanded(self) -> int:
        return self._coordinator.expanded

    def explore(self, steps: int) -> Iterator[Step]:
        return self._coordinator.explore(steps)

    def findings(self) -> list[Finding]:
        analyzer = PathAnalyzer(
            self._environment,
            self._beliefs,
            quorum=min(2, self._config.agents),
            oracle=self._config.verification is Verification.oracle,
        )
        return analyzer.candidates(self._config.threshold, self._config.max_paths)

    def telemetry(self) -> dict[str, Any]:
        links = []
        for source, destination, data in self._environment.graph.edges(data=True):
            key = (source, destination, data["data"].relation)
            links.append((*key[:2], key[2].value, self._beliefs.probability(key), self._beliefs.supporters(key)))
        return {"beliefs": links, "roles": ["explorer"] * self._config.agents, "trust": [], "messages": []}


_REGISTRY: dict[str, StrategyInfo] = {}


def register(info: StrategyInfo) -> None:
    if info.name in _REGISTRY:
        raise ValueError("Strategy already registered")
    _REGISTRY[info.name] = info


def available() -> list[StrategyInfo]:
    return list(_REGISTRY.values())


def create(environment: Environment, config: Config, prior: float) -> Strategy:
    info = _REGISTRY.get(config.strategy)
    if info is None:
        raise ValueError("Unknown strategy")
    return info.factory(environment, config, prior)


register(
    StrategyInfo(
        "cooperative",
        "Cooperative",
        "Units share readings, bid for work, question surprises and vote on every path.",
        lambda environment, config, prior: CooperativeStrategy(environment, config),
    )
)
register(
    StrategyInfo(
        "independent",
        "Independent",
        "The original behaviour. Units wander alone and are told when the network changes.",
        IndependentStrategy,
    )
)
