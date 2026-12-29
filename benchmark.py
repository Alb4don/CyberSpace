import argparse
import json
import math
from collections.abc import Callable
from statistics import fmean, stdev
from typing import Any

from .environment import Environment, demo
from .evaluation import is_open
from .models import Config, Verification
from .paths import truth_paths
from .strategies import available, create

BASELINE_PRIOR = 0.5


def episode(config: Config, build: Callable[[Config], Environment] = demo) -> tuple[int, int, int]:
    environment = build(config)
    strategy = create(environment, config, BASELINE_PRIOR)
    correct = claimed = expected = 0
    for _ in strategy.explore(config.steps):
        found = {tuple(finding.path) for finding in strategy.findings()}
        correct += sum(is_open(environment, path) for path in found)
        claimed += len(found)
        expected += len(truth_paths(environment, config.max_paths))
    return correct, claimed, expected


def interval(values: list[float]) -> dict[str, float]:
    margin = 1.96 * stdev(values) / math.sqrt(len(values)) if len(values) > 1 else 0.0
    return {"mean": round(fmean(values), 4), "margin95": round(margin, 4)}


def measure(strategy: str, episodes: int, first_seed: int = 0, **options: Any) -> dict[str, Any]:
    precisions = []
    recalls = []
    scores = []
    for seed in range(first_seed, first_seed + episodes):
        config = Config(seed=seed, strategy=strategy, verification=Verification.evidence, **options)
        correct, claimed, expected = episode(config)
        if claimed:
            precisions.append(correct / claimed)
        if expected:
            recalls.append(correct / expected)
        if claimed + expected:
            scores.append(2 * correct / (claimed + expected))
    return {
        "strategy": strategy,
        **options,
        "episodes": episodes,
        "precision": interval(precisions) if precisions else None,
        "recall": interval(recalls) if recalls else None,
        "f1": interval(scores) if scores else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare strategies without ground-truth filtering")
    parser.add_argument("--episodes", type=int, default=100, choices=range(2, 5001), metavar="2-5000")
    parser.add_argument("--steps", type=int, default=60, choices=range(1, 201), metavar="1-200")
    parser.add_argument("--first-seed", type=int, default=0, choices=range(0, 1_000_001), metavar="0-1000000")
    args = parser.parse_args()
    for agents, faulty in ((4, 0), (4, 1), (8, 0), (8, 2)):
        for info in available():
            result = measure(
                info.name, args.episodes, args.first_seed, steps=args.steps, agents=agents, faulty_agents=faulty
            )
            print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
