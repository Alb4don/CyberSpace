import json
import sqlite3
from pathlib import Path
from typing import Any

from .models import Config, Metrics, Observation

SCHEMA_VERSION = 1


class Memory:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), timeout=5)
        try:
            self._prepare()
        except sqlite3.Error:
            self.db.close()
            raise

    def _prepare(self) -> None:
        self.db.execute("PRAGMA journal_mode=WAL")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute("CREATE TABLE IF NOT EXISTS episodes (id INTEGER PRIMARY KEY, seed INTEGER NOT NULL, epoch INTEGER NOT NULL, outcome TEXT NOT NULL)")
            self.db.execute("CREATE TABLE IF NOT EXISTS observations (id INTEGER PRIMARY KEY, episode INTEGER NOT NULL REFERENCES episodes(id), payload TEXT NOT NULL)")
            self.db.execute("CREATE TABLE IF NOT EXISTS evaluations (id INTEGER PRIMARY KEY, episode INTEGER NOT NULL, payload TEXT NOT NULL)")
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version < SCHEMA_VERSION:
                columns = {row[1] for row in self.db.execute("PRAGMA table_info(episodes)")}
                if "config" not in columns:
                    self.db.execute("ALTER TABLE episodes ADD COLUMN config TEXT")
                self.db.execute("CREATE INDEX IF NOT EXISTS evaluations_episode ON evaluations(episode)")
                self.db.execute(f"PRAGMA user_version = {SCHEMA_VERSION:d}")

    def prior(self) -> float:
        row = self.db.execute("SELECT COUNT(*), SUM(CASE WHEN outcome='success' THEN 1 ELSE 0 END) FROM episodes").fetchone()
        count, successes = row
        return (2 + (successes or 0)) / (4 + count)

    def save(
        self,
        seed: int,
        epoch: int,
        observations: list[Observation],
        metrics: list[Metrics],
        config: Config | None = None,
    ) -> int:
        with self.db:
            cursor = self.db.execute(
                "INSERT INTO episodes(seed,epoch,outcome,config) VALUES(?,?,?,?)",
                (
                    seed,
                    epoch,
                    "success" if metrics[0].coverage > 0 else "failure",
                    config.model_dump_json() if config else None,
                ),
            )
            episode = int(cursor.lastrowid or 0)
            self.db.executemany(
                "INSERT INTO observations(episode,payload) VALUES(?,?)",
                [(episode, o.model_dump_json()) for o in observations],
            )
            self.db.executemany(
                "INSERT INTO evaluations(episode,payload) VALUES(?,?)",
                [(episode, m.model_dump_json()) for m in metrics],
            )
        return episode

    def count(self) -> int:
        return int(self.db.execute("SELECT COUNT(*) FROM episodes").fetchone()[0])

    def recent(self, limit: int) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT id, seed, config FROM episodes ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        episodes = []
        for identity, seed, stored in rows:
            config = json.loads(stored) if stored else {}
            metrics = self.metrics(identity)
            episodes.append(
                {
                    "id": identity,
                    "seed": seed,
                    "strategy": config.get("strategy", "independent"),
                    "verification": config.get("verification", "oracle"),
                    "agents": config.get("agents"),
                    "steps": config.get("steps"),
                    "faulty_agents": config.get("faulty_agents", 0),
                    "metrics": metrics[0].model_dump() if metrics else None,
                }
            )
        return episodes

    def metrics(self, episode: int) -> list[Metrics]:
        rows = self.db.execute("SELECT payload FROM evaluations WHERE episode=? ORDER BY id", (episode,))
        return [Metrics.model_validate_json(row[0]) for row in rows]

    def close(self) -> None:
        self.db.close()
