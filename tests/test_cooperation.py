import hashlib
import json
from itertools import pairwise

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from cybersim import strategies
from cybersim.benchmark import measure
from cybersim.cooperative import CooperativeStrategy
from cybersim.engine import Engine
from cybersim.environment import Environment, demo
from cybersim.knowledge import Knowledge, information_gain
from cybersim.messages import MessageBus, MessageKind
from cybersim.models import Config, Edge, Node, NodeKind, Observation, Relation, Scenario, Verification
from cybersim.paths import truth_paths
from cybersim.search import probable_routes, strongest_links
from cybersim.sensors import SensorArray
from cybersim.strategies import IndependentStrategy, StrategyInfo
from cybersim.unit import Unit

KEY = ("a", "b", Relation.trust)
LEGACY = {
    7: "04bbda316f0bfc56f59e2436b293b3c290a914396e65c89244a4931b8f183afe",
    42: "0f240118fcf43672878e1cf56167e45de0c049c93895719e76374501e3cb7276",
    123: "b3e9b771efe555956536441568346d5bbecc615c2e040b69a30df1dbd1e6a595",
}


def reading(agent, present, step=0):
    return Observation(
        agent=agent, step=step, source="a", destination="b", relation=Relation.trust, present=present,
        reliability=0.9, epoch=0,
    )


def frames(config, directory):
    return [payload for kind, payload in Engine(config, directory / "run.db").stream() if kind == "frame"]


@pytest.mark.parametrize("seed", LEGACY)
def test_independent_strategy_reproduces_original_release(tmp_path, seed):
    config = Config(steps=40, agents=4, seed=seed, strategy="independent", verification=Verification.oracle)
    recorded = [
        [
            frame["step"], frame["agents"], frame["epoch"], frame["expanded"], frame["events"],
            sorted([path["path"], round(path["confidence"], 10)] for path in frame["paths"]),
        ]
        for frame in frames(config, tmp_path)
    ]
    digest = hashlib.sha256(json.dumps(recorded, ensure_ascii=False).encode()).hexdigest()
    assert digest == LEGACY[seed]


@pytest.mark.parametrize("strategy", ["cooperative", "independent"])
def test_single_agent_can_report_paths(tmp_path, strategy):
    config = Config(agents=1, steps=60, seed=3, strategy=strategy)
    assert any(frame["paths"] for frame in frames(config, tmp_path))


def test_persistently_wrong_peer_loses_influence():
    knowledge = Knowledge(3)
    for step in range(12):
        knowledge.learn(reading(0, True, step))
        knowledge.learn(reading(1, True, step))
        knowledge.learn(reading(2, False, step))
    assert knowledge.trust.reliability(2) < 0.6
    assert knowledge.trust.reliability(0) > 0.85
    assert knowledge.supporters(KEY, 12) == {0, 1}
    assert knowledge.probability(KEY, 12) > 0.9


def test_certainty_fades_without_fresh_readings():
    knowledge = Knowledge(2)
    knowledge.learn(reading(0, True))
    knowledge.learn(reading(1, True))
    values = [knowledge.probability(KEY, step) for step in range(0, 40, 5)]
    assert all(later < earlier for earlier, later in pairwise(values))
    assert values[-1] > 0.5


def pair(steps=6):
    bus = MessageBus()
    units = [Unit(index, 3, "a", frozenset({"b"}), 2, bus) for index in range(3)]
    for step in range(steps):
        for unit in units:
            unit.report("a", (reading(unit.identity, True, step),), step)
    bus.begin_step()
    return bus, units


def test_surprise_is_challenged_then_confirmed_by_a_second_unit():
    bus, units = pair()
    units[0].report("a", (reading(0, False, 6),), 6)
    assert [m.kind for m in bus.current()] == [MessageKind.survey, MessageKind.challenge]
    assert units[1].appraise(6)["a"].role.value == "responder"
    units[1].report("a", (reading(1, False, 6),), 6)
    assert bus.current()[-1].kind is MessageKind.confirm
    assert all(unit.knowledge.probability(KEY, 6) < 0.05 for unit in units)


def test_noise_is_dismissed_after_two_opposing_units():
    bus, units = pair()
    units[0].report("a", (reading(0, False, 6),), 6)
    units[1].report("a", (reading(1, True, 6),), 6)
    units[2].report("a", (reading(2, True, 6),), 6)
    assert bus.current()[-1].kind is MessageKind.dismiss
    assert not units[0].challenges
    assert units[0].knowledge.probability(KEY, 6) > 0.9


def test_units_spread_out_instead_of_crowding(tmp_path):
    history = frames(Config(agents=4, steps=60, seed=11), tmp_path)
    assert sum(len(set(frame["agents"])) for frame in history) / len(history) > 1.8
    assert len({node for frame in history for node in frame["agents"]}) >= 6


def test_every_accepted_path_has_a_majority(tmp_path):
    for frame in frames(Config(agents=5, steps=60, seed=4, faulty_agents=2), tmp_path):
        for path in frame["paths"]:
            assert 2 * path["endorsements"] > 5
            assert path["confidence"] >= 0.72
            assert path["verified"] is False


def test_cooperative_run_ignores_stored_history(tmp_path):
    config = Config(steps=30, agents=4, seed=9)
    first = [frame["paths"] for frame in frames(config, tmp_path)]
    assert first == [frame["paths"] for frame in frames(config, tmp_path)]


def test_oracle_mode_never_reports_a_closed_path():
    config = Config(steps=60, agents=4, seed=2, verification=Verification.oracle)
    environment = demo(config)
    strategy = CooperativeStrategy(environment, config)
    for _ in strategy.explore(60):
        assert {tuple(item.path) for item in strategy.findings()} <= truth_paths(environment, 128)


def test_units_never_read_the_real_network_except_through_sensors(monkeypatch):
    config = Config(steps=30, agents=4, seed=2)
    environment = demo(config)
    strategy = CooperativeStrategy(environment, config)
    calls = 0
    original = environment.allowed

    def counted(*arguments):
        nonlocal calls
        calls += 1
        return original(*arguments)

    monkeypatch.setattr(environment, "allowed", counted)
    for _ in strategy.explore(30):
        strategy.findings()
    assert calls == strategy.expanded


def test_cooperation_beats_independent_exploration():
    for options in ({"agents": 4, "steps": 60}, {"agents": 4, "steps": 60, "faulty_agents": 1}):
        together = measure("cooperative", 20, 9000, **options)
        alone = measure("independent", 20, 9000, **options)
        assert together["f1"]["mean"] > alone["f1"]["mean"] + 0.1


def test_new_strategy_plugs_in_without_core_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(strategies, "_REGISTRY", dict(strategies._REGISTRY))
    strategies.register(StrategyInfo("custom", "Custom", "Example", IndependentStrategy))
    assert len(frames(Config(strategy="custom", steps=3), tmp_path)) == 3
    with pytest.raises(ValueError, match="already registered"):
        strategies.register(StrategyInfo("custom", "Custom", "Example", IndependentStrategy))
    with pytest.raises(ValueError, match="Unknown"):
        frames(Config(strategy="absent"), tmp_path)


def test_faulty_sensors_are_repeatable_and_bounded():
    config = Config(agents=6, faulty_agents=2, seed=5)
    assert SensorArray.from_config(config).faulty == SensorArray.from_config(config).faulty
    assert len(SensorArray.from_config(config).faulty) == 2
    with pytest.raises(ValueError, match="working sensor"):
        Config(agents=2, faulty_agents=2)


@given(st.floats(0, 1), st.floats(0.5, 0.97))
def test_information_gain_is_a_bounded_quantity(probability, reliability):
    assert 0 <= information_gain(probability, reliability) <= 1


@st.composite
def networks(draw):
    count = draw(st.integers(2, 8))
    names = [f"n{index}" for index in range(count)]
    nodes = [
        Node(
            id=name, kind=draw(st.sampled_from(NodeKind)), x=float(index), y=0.0, vulnerable=draw(st.booleans()),
            patched=draw(st.booleans()), active=draw(st.booleans()), target=draw(st.booleans()),
        )
        for index, name in enumerate(names)
    ]
    keys = draw(st.sets(st.tuples(st.sampled_from(names), st.sampled_from(names), st.sampled_from(Relation)), max_size=20))
    edges = [Edge(source=a, destination=b, relation=r) for a, b, r in sorted(keys)]
    return Scenario(nodes=nodes, edges=edges, start=names[0])


@settings(max_examples=60, deadline=None)
@given(networks(), st.integers(1, 5), st.integers(0, 4), st.integers(0, 2**32 - 1))
def test_any_valid_network_runs_and_keeps_invariants(scenario, agents, faulty, seed):
    for name in ("cooperative", "independent"):
        config = Config(agents=agents, faulty_agents=min(faulty, agents - 1), steps=12, seed=seed, strategy=name)
        environment = Environment(scenario, config)
        strategy = strategies.create(environment, config, 0.5)
        for _, positions, _, _ in strategy.explore(12):
            assert set(positions) <= set(environment.graph.nodes)
            for finding in strategy.findings():
                assert finding.path[0] == scenario.start
                assert finding.path[-1] in environment.targets()
                assert len(set(finding.path)) == len(finding.path)
                assert all(environment.graph.has_edge(*hop) for hop in pairwise(finding.path))


@settings(max_examples=100, deadline=None)
@given(networks(), st.floats(0.05, 0.99))
def test_route_search_agrees_with_exhaustive_search(scenario, threshold):
    environment = Environment(scenario, Config())
    edges = [(u, v, Relation(k), 0.9) for u, v, k in environment.graph.edges(keys=True) if environment.allowed(u, v)]
    routes, _ = probable_routes(strongest_links(edges), scenario.start, environment.targets(), threshold, 10_000, 100_000)
    expected = {path for path in truth_paths(environment, 10_000) if 0.9 ** (len(path) - 1) >= threshold + 1e-9}
    assert expected <= {route.path for route in routes}
    assert all(route.probability >= threshold for route in routes)
    assert {route.path for route in routes} <= truth_paths(environment, 10_000)
