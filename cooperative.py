from collections.abc import Iterator
from statistics import median
from typing import Any

import numpy as np

from .environment import Environment
from .messages import Message, MessageBus, MessageKind
from .models import Config, Finding, Observation, Verification
from .search import Route
from .sensors import NOMINAL_RELIABILITY, SensorArray
from .unit import Bid, Role, Unit

MUTATION_INTERVAL = 9
CROWDING = 0.4


class CooperativeStrategy:
    def __init__(self, environment: Environment, config: Config):
        self._environment = environment
        self._config = config
        world, sensing = np.random.SeedSequence(config.seed).spawn(2)
        self._world = np.random.default_rng(world)
        self._sensing = np.random.default_rng(sensing)
        self._sensors = SensorArray.from_config(config)
        self._bus = MessageBus()
        self._quorum = min(2, config.agents)
        self._units = [
            Unit(index, config.agents, environment.start, environment.targets(), self._quorum, self._bus)
            for index in range(config.agents)
        ]
        self._accepted: list[Finding] = []
        self._step = 0
        self.expanded = 0

    def explore(self, steps: int) -> Iterator[tuple[int, list[str], list[str], list[Observation]]]:
        observations: list[Observation] = []
        for step in range(steps):
            self._step = step
            self._bus.begin_step()
            world_events = []
            if step and step % MUTATION_INTERVAL == 0:
                self._environment.mutate(self._world)
                world_events.append("World changed; units were not told")
            for unit, node in self._auction(step):
                readings = self._survey(unit.identity, node, step)
                observations.extend(readings)
                unit.report(node, readings, step)
            for unit in self._units:
                unit.review_peers(step)
            self._vote(step)
            events = [self._describe(message) for message in self._bus.current()]
            yield step, [unit.position for unit in self._units], events + world_events, observations

    def findings(self) -> list[Finding]:
        return list(self._accepted)

    def telemetry(self) -> dict[str, Any]:
        links = []
        for source, destination, data in self._environment.graph.edges(data=True):
            key = (source, destination, data["data"].relation)
            opinions = [unit.knowledge.probability(key, self._step) for unit in self._units]
            supporters = [len(unit.knowledge.supporters(key, self._step)) for unit in self._units]
            links.append((*key[:2], key[2].value, median(opinions), int(median(supporters))))
        return {
            "beliefs": links,
            "roles": [unit.role.value for unit in self._units],
            "trust": [
                median(unit.knowledge.trust.reliability(agent) for unit in self._units)
                for agent in range(self._config.agents)
            ],
            "messages": [message.summary() for message in self._bus.current()],
        }

    def _auction(self, step: int) -> list[tuple[Unit, str]]:
        books: dict[int, dict[str, Bid]] = {unit.identity: unit.appraise(step) for unit in self._units}
        crowd: dict[str, int] = {}
        waiting = {unit.identity: unit for unit in self._units}
        awarded: list[tuple[Unit, str]] = []
        while waiting:
            score, _, node, identity = max(
                (bid.value * CROWDING ** crowd.get(name, 0) if bid.value > 0 else bid.value, -index, name, index)
                for index in waiting
                for name, bid in self._book(books, index).items()
            )
            unit = waiting.pop(identity)
            bid = books[identity].get(node, Bid(0.0, Role.patrol))
            rivals = sum(node in books[index] for index in waiting)
            unit.role = bid.role
            crowd[node] = crowd.get(node, 0) + 1
            awarded.append((unit, node))
            detail = f"{bid.role.value}, bid {score:.2f} against {rivals} other{'s' if rivals != 1 else ''}"
            self._bus.publish(Message(MessageKind.award, step, identity, node, detail))
        return awarded

    def _book(self, books: dict[int, dict[str, Bid]], index: int) -> dict[str, Bid]:
        return books[index] or {self._units[index].position: Bid(0.0, Role.patrol)}

    def _survey(self, agent: int, node: str, step: int) -> tuple[Observation, ...]:
        readings = []
        for _, destination, data in self._environment.graph.out_edges(node, data=True):
            relation = data["data"].relation
            present = self._environment.allowed(node, destination, relation)
            readings.append(
                Observation(
                    agent=agent,
                    step=step,
                    source=node,
                    destination=destination,
                    relation=relation,
                    present=self._sensors.read(agent, present, self._sensing),
                    reliability=NOMINAL_RELIABILITY,
                    epoch=self._environment.epoch,
                )
            )
        self.expanded += len(readings)
        return tuple(readings)

    def _vote(self, step: int) -> None:
        threshold = self._config.threshold
        proposals: dict[tuple[str, ...], tuple[int, Route]] = {}
        for unit in self._units:
            for route in unit.propose(threshold, step):
                proposals.setdefault(route.path, (unit.identity, route))
        accepted = []
        previous = {tuple(finding.path) for finding in self._accepted}
        for path, (proposer, route) in proposals.items():
            votes = sum(unit.endorses(route, threshold, step) for unit in self._units)
            if 2 * votes <= len(self._units) or not self._permitted(route):
                continue
            confidence = median(self._confidence(unit, route, step) for unit in self._units)
            accepted.append(
                Finding(
                    path=list(path),
                    confidence=confidence,
                    verified=self._config.verification is Verification.oracle,
                    endorsements=votes,
                )
            )
            if path not in previous:
                detail = f"accepted by {votes} of {len(self._units)}"
                self._bus.publish(Message(MessageKind.propose, step, proposer, " > ".join(path), detail))
        accepted.sort(key=lambda finding: (-finding.confidence, finding.path))
        self._accepted = accepted[: self._config.max_paths]
        current = {tuple(finding.path) for finding in self._accepted}
        for path in sorted(previous - current):
            self._bus.publish(Message(MessageKind.withdraw, step, 0, " > ".join(path), "lost majority support"))

    def _permitted(self, route: Route) -> bool:
        if self._config.verification is not Verification.oracle:
            return True
        hops = zip(route.path, route.path[1:], route.relations, strict=False)
        return all(self._environment.allowed(source, destination, relation) for source, destination, relation in hops)

    @staticmethod
    def _confidence(unit: Unit, route: Route, step: int) -> float:
        confidence = 1.0
        for source, destination, relation in zip(route.path, route.path[1:], route.relations, strict=False):
            confidence *= unit.knowledge.probability((source, destination, relation), step)
        return confidence

    @staticmethod
    def _describe(message: Message) -> str:
        if message.kind is MessageKind.withdraw:
            return f"Team withdrew {message.subject}: {message.detail}"
        if message.kind is MessageKind.survey:
            positive = sum(item.present for item in message.observations)
            return f"Unit {message.sender + 1} surveyed {message.subject}: {positive}/{len(message.observations)} links open"
        suffix = f": {message.detail}" if message.detail else ""
        return f"Unit {message.sender + 1} {message.kind.value} {message.subject}{suffix}"
