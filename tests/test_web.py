import json
import re
import time

import pytest
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from cybersim import web
from cybersim.web import MAX_BODY, STATIC, create_app, serve

ORIGIN = "http://127.0.0.1:8086"


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "web.db"), base_url=ORIGIN, raise_server_exceptions=False) as session:
        yield session


def run(client, **settings):
    response = client.post("/api/simulations", json=settings)
    return response, [json.loads(line) for line in response.text.splitlines()] if response.status_code == 200 else []


def test_run_streams_frames_then_result_and_is_logged(client):
    response, events = run(client, steps=12, agents=3, faulty_agents=1)
    assert response.headers["content-type"] == "application/x-ndjson"
    assert [event["type"] for event in events] == ["frame"] * 12 + ["complete"]
    history = client.get("/api/episodes").json()
    assert history["total"] == 1
    assert history["episodes"][0]["agents"] == 3
    export = client.get(f"/api/episodes/{events[-1]['episode']}/metrics.csv")
    assert export.text.startswith("method,coverage,false_positive_rate")
    assert export.headers["content-disposition"] == 'attachment; filename="episode-1.csv"'


def test_sample_scenario_is_accepted(client):
    scenario = json.loads((STATIC / "sample-scenario.json").read_text())
    _, events = run(client, steps=5, scenario=scenario)
    assert events[-1]["type"] == "complete"
    assert len(events[0]["frame"]["nodes"]) == len(scenario["nodes"])


def test_every_response_carries_security_headers(client):
    for path in ("/", "/api/episodes", "/static/app.js", "/missing"):
        headers = client.get(path).headers
        assert "default-src 'none'" in headers["content-security-policy"]
        assert "unsafe" not in headers["content-security-policy"]
        assert headers["x-content-type-options"] == "nosniff"
        assert "access-control-allow-origin" not in headers


@pytest.mark.parametrize("headers", [{"origin": "https://evil.example"}, {"origin": "null"}, {"sec-fetch-site": "cross-site"}])
def test_other_sites_cannot_start_runs(client, headers):
    assert client.post("/api/simulations", json={}, headers=headers).status_code == 403


def test_unknown_host_is_refused(client):
    response = client.get("/api/episodes", headers={"host": "rebind.example"})
    assert response.status_code == 400
    assert response.headers["x-frame-options"] == "DENY"


@pytest.mark.parametrize("host", ["127.0.0.1:8086", "localhost:8086", "[::1]:8086"])
def test_loopback_names_are_served(client, host):
    assert client.get("/api/health", headers={"host": host}).status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        {"agents": 0}, {"agents": "4"}, {"steps": 201}, {"threshold": 0}, {"seed": -1}, {"extra": 1},
        {"agents": 2, "faulty_agents": 2}, {"strategy": "absent"}, {"strategy": "__import__('os')"},
        {"scenario": {"nodes": [], "edges": [], "start": "x"}},
        {"scenario": {"nodes": [{"id": "<script>", "kind": "host", "x": 0.0, "y": 0.0}], "edges": [], "start": "<script>"}},
    ],
)
def test_invalid_settings_are_explained_without_echoing_input(client, body):
    response = client.post("/api/simulations", json=body)
    assert response.status_code == 422
    assert set(response.json()) == {"message"}
    assert "script" not in response.text and "import" not in response.text and "pydantic" not in response.text


def test_request_limits(client):
    assert client.post("/api/simulations", content=b"{}", headers={"content-type": "text/plain"}).status_code == 415
    large = b" " * (MAX_BODY + 1)
    assert client.post("/api/simulations", content=large, headers={"content-type": "application/json"}).status_code == 413
    nodes = [{"id": f"n{i}", "kind": "host", "x": 0.0, "y": 0.0} for i in range(65)]
    scenario = {"nodes": nodes, "edges": [], "start": "n0"}
    assert client.post("/api/simulations", json={"scenario": scenario}).status_code == 422


@pytest.mark.parametrize("path", ["/static/../web.py", "/static/%2e%2e/web.py", "/static/..%2f..%2fpyproject.toml", "/docs", "/openapi.json"])
def test_source_and_schema_are_not_served(client, path):
    response = client.get(path)
    assert response.status_code == 404
    assert "import" not in response.text


@pytest.mark.parametrize("episode", ["0", "-1", "1 OR 1=1", "1'--", str(2**63)])
def test_episode_identifier_is_strict(client, episode):
    assert client.get(f"/api/episodes/{episode}/metrics.csv").status_code == 422
    assert client.get("/api/episodes/999/metrics.csv").status_code == 404


def test_failures_hide_details_from_user_and_log(client, monkeypatch, capsys):
    secret = "hunter2 /private/path"

    class Broken:
        def __init__(self, *_):
            raise RuntimeError(secret)

    web_log = []
    monkeypatch.setattr("cybersim.diagnostics.logging.Logger.error", lambda *a, **k: web_log.append(str((a, k))))
    monkeypatch.setattr(web, "Memory", Broken)
    monkeypatch.setattr(web, "Engine", Broken)
    response = client.get("/api/episodes")
    assert response.status_code == 500
    assert set(response.json()) == {"message", "reference"}
    streamed = client.post("/api/simulations", json={}).text
    output = response.text + streamed + "".join(web_log) + "".join(capsys.readouterr())
    assert json.loads(streamed)["type"] == "error"
    assert len(web_log) == 2
    assert response.json()["reference"] in web_log[0]
    assert "hunter2" not in output and "Traceback" not in output


def test_slots_are_limited_and_returned(tmp_path):
    runner = web.Runner(tmp_path / "x.db")
    assert runner.reserve() and runner.reserve() and not runner.reserve()
    runner.release()
    assert runner.reserve()


def test_slots_survive_many_runs(client):
    for _ in range(5):
        response, _ = run(client, steps=2)
        assert response.status_code == 200
        time.sleep(0.05)


def test_time_limit_ends_long_runs(client, monkeypatch):
    monkeypatch.setattr(web, "RUN_SECONDS", 0.0)
    _, events = run(client, steps=200)
    assert events[-1]["type"] == "error"
    assert len(events) < 10


def test_public_binding_needs_a_named_host(tmp_path):
    for arguments in (("0.0.0.0", 8086, []), ("0.0.0.0", 8086, ["*"]), ("127.0.0.1", 0, []), ("127.0.0.1", 8086, ["*.x"])):
        with pytest.raises(ValueError):
            serve(tmp_path / "x.db", *arguments)


JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=20),
    lambda children: st.lists(children, max_size=4) | st.dictionaries(st.text(max_size=12), children, max_size=4),
    max_leaves=12,
)
FIELDS = st.sampled_from(["seed", "agents", "steps", "threshold", "faulty_agents", "strategy", "verification", "scenario"])


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.one_of(st.binary(max_size=300), st.dictionaries(FIELDS, JSON, min_size=1, max_size=4).map(lambda v: json.dumps(v).encode())))
def test_fuzzed_requests_never_fail_the_server(client, body):
    response = client.post("/api/simulations", content=body, headers={"content-type": "application/json"})
    assert response.status_code in {200, 422, 503}


def test_page_has_no_inline_code_and_every_id_used_exists():
    page = (STATIC / "index.html").read_text()
    script = (STATIC / "app.js").read_text()
    assert not re.search(r"\son\w+=|\sstyle=|<script>|<style", page)
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(", script)
    identifiers = set(re.findall(r'\sid="([^"]+)"', page))
    assert set(re.findall(r'\$\("([^"]+)"\)', script)) <= identifiers
    assert not re.search(r'(?:src|href)="https?:', page)
