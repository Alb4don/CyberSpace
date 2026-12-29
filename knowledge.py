import math
from dataclasses import dataclass

from .models import Observation, Relation

EdgeKey = tuple[str, str, Relation]

RETENTION = 0.9
SENDER_LIMIT = math.log(0.95 / 0.05)
RELIABILITY_CEILING = 0.97
TRUST_FLOOR = 0.6
SUPPORT_FLOOR = 0.25
CLAIMED_RELIABILITY = 0.9
TRUST_STRENGTH = 5.0
CONFIDENT_MARGIN = 0.5
CHANGE_RATE = 0.02
EVIDENCE_LIMIT = 4.0


@dataclass(slots=True)
class Evidence:
    net: float
    step: int

    def at(self, step: int) -> float:
        return self.net * RETENTION ** max(0, step - self.step)


def logistic(value: float) -> float:
    return 1 / (1 + math.exp(-max(-40.0, min(40.0, value))))


def entropy(probability: float) -> float:
    p = min(1 - 1e-12, max(1e-12, probability))
    return -(p * math.log2(p) + (1 - p) * math.log2(1 - p))


def after_drift(probability: float, age: int) -> float:
    changed = (1 - (1 - 2 * CHANGE_RATE) ** max(0, age)) / 2
    return probability * (1 - changed) + (1 - probability) * changed


def information_gain(probability: float, reliability: float) -> float:
    positive = probability * reliability + (1 - probability) * (1 - reliability)
    negative = 1 - positive
    if positive <= 0 or negative <= 0:
        return 0.0
    after = positive * entropy(probability * reliability / positive)
    after += negative * entropy(probability * (1 - reliability) / negative)
    return max(0.0, entropy(probability) - after)


class TrustModel:
    def __init__(self, count: int):
        self.count = count
        self._agree = [TRUST_STRENGTH * CLAIMED_RELIABILITY] * count
        self._disagree = [TRUST_STRENGTH * (1 - CLAIMED_RELIABILITY)] * count
        self._reliability = [CLAIMED_RELIABILITY] * count
        self._weight = [self._log_odds(CLAIMED_RELIABILITY)] * count

    @staticmethod
    def _log_odds(reliability: float) -> float:
        bounded = min(RELIABILITY_CEILING, max(0.5, reliability))
        return math.log(bounded / (1 - bounded))

    def reliability(self, agent: int) -> float:
        return self._reliability[agent]

    def weight(self, agent: int) -> float:
        return self._weight[agent]

    def record(self, agent: int, present: bool, peer_probability: float) -> None:
        margin = abs(2 * peer_probability - 1)
        if margin < CONFIDENT_MARGIN:
            return
        agreement = peer_probability if present else 1 - peer_probability
        self._agree[agent] += margin * agreement
        self._disagree[agent] += margin * (1 - agreement)
        self._reliability[agent] = self._agree[agent] / (self._agree[agent] + self._disagree[agent])
        self._weight[agent] = self._log_odds(self._reliability[agent])


class Knowledge:
    def __init__(self, count: int, prior: float = 0.5):
        self.trust = TrustModel(count)
        self.surveyed: dict[str, int] = {}
        self._prior = math.log(prior / (1 - prior))
        self._evidence: dict[EdgeKey, dict[int, Evidence]] = {}
        self._cached_step = -1
        self._probabilities: dict[EdgeKey, float] = {}

    @property
    def edges(self) -> list[EdgeKey]:
        return list(self._evidence)

    def learn(self, observation: Observation) -> None:
        key = (observation.source, observation.destination, observation.relation)
        senders = self._evidence.setdefault(key, {})
        others = self.probability(key, observation.step, exclude=observation.agent)
        self.trust.record(observation.agent, observation.present, others)
        previous = senders.get(observation.agent)
        carried = previous.at(observation.step) if previous else 0.0
        self._probabilities.clear()
        senders[observation.agent] = Evidence(carried + (1 if observation.present else -1), observation.step)

    def forget(self, key: EdgeKey, readings: list[Observation]) -> None:
        self._probabilities.clear()
        self._evidence[key] = {
            item.agent: Evidence(1 if item.present else -1, item.step) for item in readings
        }

    def probability(self, key: EdgeKey, step: int, exclude: int | None = None) -> float:
        if exclude is not None:
            return self._estimate(key, step, exclude)
        if step != self._cached_step:
            self._probabilities.clear()
            self._cached_step = step
        cached = self._probabilities.get(key)
        if cached is None:
            cached = self._probabilities[key] = self._estimate(key, step, None)
        return cached

    def _estimate(self, key: EdgeKey, step: int, exclude: int | None) -> float:
        total = self._prior
        checked = -1
        for agent, evidence in self._evidence.get(key, {}).items():
            if agent == exclude:
                continue
            weight = self.trust.weight(agent)
            if weight > 0:
                total += max(-SENDER_LIMIT, min(SENDER_LIMIT, weight * evidence.at(step)))
            if evidence.step > checked and self._credible(agent):
                checked = evidence.step
        age = step - checked if checked >= 0 else 0
        return after_drift(logistic(max(-EVIDENCE_LIMIT, min(EVIDENCE_LIMIT, total))), age)

    def _credible(self, agent: int) -> bool:
        return self.trust.reliability(agent) >= TRUST_FLOOR

    def supporters(self, key: EdgeKey, step: int) -> set[int]:
        return {
            agent
            for agent, evidence in self._evidence.get(key, {}).items()
            if evidence.at(step) >= SUPPORT_FLOOR and self._credible(agent)
        }
