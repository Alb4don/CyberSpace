import sqlite3

from cybersim.engine import Engine
from cybersim.models import Config
from cybersim.storage import Memory


def test_database_from_the_original_release_is_upgraded(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE episodes (id INTEGER PRIMARY KEY, seed INTEGER NOT NULL, epoch INTEGER NOT NULL, outcome TEXT NOT NULL)")
        db.execute("CREATE TABLE observations (id INTEGER PRIMARY KEY, episode INTEGER NOT NULL REFERENCES episodes(id), payload TEXT NOT NULL)")
        db.execute("CREATE TABLE evaluations (id INTEGER PRIMARY KEY, episode INTEGER NOT NULL, payload TEXT NOT NULL)")
        db.execute("INSERT INTO episodes(seed, epoch, outcome) VALUES (5, 1, 'success')")
    db.close()
    Engine(Config(steps=5), path).run()
    memory = Memory(path)
    recent = memory.recent(10)
    memory.close()
    assert [item["id"] for item in recent] == [2, 1]
    assert recent[0]["strategy"] == "cooperative"
    assert recent[1]["strategy"] == "independent"
    assert recent[1]["metrics"] is None


def test_abandoned_run_is_not_saved(tmp_path):
    events = Engine(Config(steps=20), tmp_path / "run.db").stream()
    next(events)
    events.close()
    memory = Memory(tmp_path / "run.db")
    assert memory.count() == 0
    memory.close()
