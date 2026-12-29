import numpy as np

from .models import Config

NOMINAL_RELIABILITY = 0.9
FAULTY_RELIABILITY = 0.25
FAULT_STREAM = 0xFA017


class SensorArray:
    def __init__(self, count: int, faulty: frozenset[int] = frozenset()):
        self.count = count
        self.faulty = faulty

    @classmethod
    def from_config(cls, config: Config) -> "SensorArray":
        if not config.faulty_agents:
            return cls(config.agents)
        rng = np.random.default_rng([config.seed, FAULT_STREAM])
        chosen = rng.choice(config.agents, size=config.faulty_agents, replace=False)
        return cls(config.agents, frozenset(int(agent) for agent in chosen))

    def read(self, agent: int, present: bool, rng: np.random.Generator) -> bool:
        accuracy = FAULTY_RELIABILITY if agent in self.faulty else NOMINAL_RELIABILITY
        return present if rng.random() < accuracy else not present
