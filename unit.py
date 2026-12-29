from collections import deque
from dataclasses import dataclass
from enum import Enum

from .knowledge import TRUST_FLOOR, EdgeKey, Knowledge, information_gain
from .messages import Message, MessageBus, MessageKind
from .models import Observation
from .search import Route, probable_routes, strongest_links

FRONTIER_VALUE = 1.2
CHALLENGE_VALUE = 0.9
QUORUM_VALUE = 0.5
OFF_ROUTE_RELEVANCE = 0.25
PLAUSIBLE = 0.3
TRAVEL_COST = 0.04
SURPRISE = 0.8
CHALLENGE_LIFETIME = 8
ROUTE_BUDGET = 1_500
MAX_PROPOSALS = 32


class Role(str, Enum):
    scout = "scout"
    responder = "responder"
    verifier = "verifier"
    patrol = "patrol"


@dataclass(frozen=True, slots=True)
class Bid:
    value: float
    role: Role


@dataclass(slots=True)
class Challenge:
    step: int
    present: bool
    readings: list[Observation]
    opposed: set[int]


class Unit:
    def __init__(self, identity: int, count: int, start: str, targets: frozenset[str], quorum: int, bus: MessageBus):
        self.identity = identity
        self.position = start
        self.role = Role.scout
        self.knowledge = Knowledge(count)
        self.challenges: dict[EdgeKey, Challenge] = {}
        self._start = start
        self._targets = targets
        self._quorum = quorum
        self._bus = bus
        self._distrusted: set[int] = set()
        bus.subscribe(self.receive)

    def receive(self, message: Message) -> None:
        if message.kind is not MessageKind.survey:
            return
        self.knowledge.surveyed[message.subject] = message.step
        for observation in message.observations:
            self._assess(observation)

    def report(self, node: str, observations: tuple[Observation, ...], step: int) -> None:
        self.position = node
        self._bus.publish(Message(MessageKind.survey, step, self.identity, node, observations=observations))

    def _assess(self, item: Observation) -> None:
        key = (item.source, item.destination, item.relation)
        credible = self.knowledge.trust.reliability(item.agent) >= TRUST_FLOOR
        before = self.knowledge.probability(key, item.step)
        self.knowledge.learn(item)
        challenge = self.challenges.get(key)
        if challenge is not None and item.step - challenge.step > CHALLENGE_LIFETIME:
            del self.challenges[key]
            challenge = None
        if not credible:
            return
        if challenge is None:
            surprising = before <= 1 - SURPRISE if item.present else before >= SURPRISE
            if surprising and self._quorum > 1:
                self.challenges[key] = Challenge(item.step, item.present, [item], set())
                self._announce(MessageKind.challenge, item, "contradicts the shared picture")
            return
        if item.present != challenge.present:
            challenge.opposed.add(item.agent)
            if len(challenge.opposed) >= self._quorum:
                del self.challenges[key]
                self._announce(MessageKind.dismiss, item, "earlier reading was noise")
            return
        challenge.readings.append(item)
        if len({reading.agent for reading in challenge.readings}) >= self._quorum:
            self.knowledge.forget(key, challenge.readings)
            del self.challenges[key]
            state = "open" if item.present else "closed"
            self._announce(MessageKind.confirm, item, f"link is now {state}")

    def _announce(self, kind: MessageKind, item: Observation, detail: str) -> None:
        if item.agent == self.identity:
            self._bus.publish(Message(kind, item.step, self.identity, f"{item.source} > {item.destination}", detail))

    def review_peers(self, step: int) -> None:
        for agent in range(self.knowledge.trust.count):
            doubtful = self.knowledge.trust.reliability(agent) < TRUST_FLOOR
            if doubtful and agent not in self._distrusted:
                self._distrusted.add(agent)
                self._bus.publish(
                    Message(MessageKind.distrust, step, self.identity, f"unit {agent + 1}", "readings discounted")
                )
            elif not doubtful:
                self._distrusted.discard(agent)

    def appraise(self, step: int) -> dict[str, Bid]:
        probabilities = {key: self.knowledge.probability(key, step) for key in self.knowledge.edges}
        known = {self._start} | set(self.knowledge.surveyed)
        known.update(key[1] for key in probabilities)
        ahead, behind = self._plausible_regions(probabilities)
        distances = self._distances(probabilities)
        gains: dict[str, dict[Role, float]] = {node: {} for node in known}
        for key, probability in probabilities.items():
            source, destination, _ = key
            on_route = source in ahead and destination in behind
            relevance = 1.0 if on_route else OFF_ROUTE_RELEVANCE
            node = gains[source]
            gain = relevance * information_gain(probability, self.knowledge.trust.reliability(self.identity))
            node[Role.patrol] = node.get(Role.patrol, 0.0) + gain
            supporters = self.knowledge.supporters(key, step)
            if on_route and probability >= 0.5 and len(supporters) < self._quorum and self.identity not in supporters:
                node[Role.verifier] = node.get(Role.verifier, 0.0) + QUORUM_VALUE
            challenge = self.challenges.get(key)
            if challenge and all(item.agent != self.identity for item in challenge.readings):
                node[Role.responder] = node.get(Role.responder, 0.0) + CHALLENGE_VALUE * relevance
        bids = {}
        for name, parts in gains.items():
            if name not in self.knowledge.surveyed:
                relevance = 1.0 if name in ahead else OFF_ROUTE_RELEVANCE
                parts[Role.scout] = FRONTIER_VALUE * relevance
            if parts:
                role = max(parts, key=lambda item: (parts[item], item.value))
                cost = TRAVEL_COST * distances.get(name, len(known))
                bids[name] = Bid(sum(parts.values()) - cost, role)
        return bids

    def propose(self, threshold: float, step: int) -> list[Route]:
        edges = []
        for key in self.knowledge.edges:
            probability = self.knowledge.probability(key, step)
            if probability >= threshold:
                edges.append((*key, probability))
        routes, _ = probable_routes(
            strongest_links(edges), self._start, self._targets, threshold, MAX_PROPOSALS, ROUTE_BUDGET
        )
        return routes

    def endorses(self, route: Route, threshold: float, step: int) -> bool:
        probability = 1.0
        for source, destination, relation in zip(route.path, route.path[1:], route.relations, strict=False):
            key = (source, destination, relation)
            if len(self.knowledge.supporters(key, step)) < self._quorum:
                return False
            probability *= self.knowledge.probability(key, step)
        return probability >= threshold

    def _plausible_regions(self, probabilities: dict[EdgeKey, float]) -> tuple[set[str], set[str]]:
        forward: dict[str, set[str]] = {}
        backward: dict[str, set[str]] = {}
        nodes = {self._start}
        for (source, destination, _), probability in probabilities.items():
            nodes.update((source, destination))
            if probability >= PLAUSIBLE:
                forward.setdefault(source, set()).add(destination)
                backward.setdefault(destination, set()).add(source)
        goals = {node for node in nodes if node in self._targets or node not in self.knowledge.surveyed}
        return set(_hops(forward, {self._start})), set(_hops(backward, goals))

    def _distances(self, probabilities: dict[EdgeKey, float]) -> dict[str, int]:
        neighbours: dict[str, set[str]] = {}
        for source, destination, _ in probabilities:
            neighbours.setdefault(source, set()).add(destination)
            neighbours.setdefault(destination, set()).add(source)
        return _hops(neighbours, {self.position})


def _hops(neighbours: dict[str, set[str]], origins: set[str]) -> dict[str, int]:
    distances = dict.fromkeys(sorted(origins), 0)
    queue = deque(distances)
    while queue:
        node = queue.popleft()
        for neighbour in neighbours.get(node, ()):
            if neighbour not in distances:
                distances[neighbour] = distances[node] + 1
                queue.append(neighbour)
    return distances
