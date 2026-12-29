# `Overview`

- This is an oracle assisted simulator and should not be interpreted as real world vulnerability detection. 

https://github.com/user-attachments/assets/03a72a73-b30a-4d2f-86b6-0f3c3af6c428


### `Setup`

    python -m venv .venv
    python -m pip install -e '.[test]'
    python -m pytest -q
    python -m cybersim.main --web
    python -m cybersim.main --headless
    python -m cybersim.main

- On Windows, activate the virtual environment with `.venv\Scripts\activate` before running pip, or use `.venv\Scripts\python -m pip ...`.
- `--web` serves the browser console at `http://127.0.0.1:8086`. No option opens the desktop window. `--headless` prints JSON.

### `How the units cooperate`

- Each unit keeps its own evidence and its own opinion of every peer. They start with the names of the start node and the targets. In the default mode everything else comes from their sensors.

- **Survey sharing.** Readings travel over a message bus. Each unit weighs them by how reliable it judges the sender.
- **Work auction.** Units bid on nodes by expected information gain, open disputes, missing second opinions and travel. A node already taken is worth less, which spreads the team out.
- **Emergent jobs.** Scout, verifier, responder and patrol are labels for the largest part of the winning bid. Nobody assigns them.
- **Change detection.** Certainty decays with time since the last trusted reading. A surprising reading opens a dispute. A second unit confirms it and old evidence is dropped, or two units oppose it and it is dismissed.
- **Voting.** Any unit proposes a path. It is accepted when more than half the units find that every link has two trusted backers and the whole chain clears the threshold.

- The bus runs in one process. Faulty units have bad sensors but follow the protocol. The simulator does not model units that lie in auctions or votes.

### `Measured behaviour`

- Settings were tuned on seeds from 5000.

| Built-in network | Precision | Recall | F1 |
| --- | --- | --- | --- |
| 4 units, cooperative | 0.880 ± 0.010 | 0.762 ± 0.013 | 0.814 ± 0.011 |
| 4 units, independent, told of changes | 0.974 ± 0.007 | 0.381 ± 0.014 | 0.536 ± 0.015 |
| 4 units, independent, not told | 0.810 ± 0.017 | 0.626 ± 0.018 | 0.692 ± 0.016 |
| 4 units, 1 faulty, cooperative | 0.843 ± 0.017 | 0.578 ± 0.022 | 0.669 ± 0.021 |
| 4 units, 1 faulty, independent, told of changes | 0.859 ± 0.023 | 0.213 ± 0.014 | 0.325 ± 0.018 |
| 8 units, 2 faulty, cooperative | 0.898 ± 0.010 | 0.722 ± 0.015 | 0.794 ± 0.012 |
| 8 units, 2 faulty, independent, told of changes | 0.873 ± 0.016 | 0.471 ± 0.016 | 0.598 ± 0.015 |

- Precision averages only episodes that reported a path. `python -m cybersim.benchmark --episodes 300` repeats the cooperative and told-of-changes rows.
- The change rate assumed by the units (2% per step per link) suits this simulator and would need revisiting for another world model.

### `Verification modes`

- `--verification evidence` (default) reports what the units believe. False paths are possible and are counted.

- `verified` is `false`. `--verification oracle` removes any path the real network would refuse, as version 1.0 did. Its false positive rate is always zero, so it measures nothing.

- `--strategy independent --verification oracle` reproduces version 1.0 for the same seed and an empty database.

### `Adding a strategy`

- Implement `explore`, `findings`, `telemetry` and `expanded` from the `Strategy` protocol, then call `register(StrategyInfo(...))` in `strategies.py`.
- The command line, desktop window, browser console and benchmark list it without further changes.
