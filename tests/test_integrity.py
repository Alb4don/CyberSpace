import ast
import importlib
import io
import json
import subprocess
import sys
import tokenize
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import cybersim
from cybersim.offline import PacketRecord, encode_simulated_packet, parse_simulated_packet

PACKAGE = Path(cybersim.__file__).parent
SOURCES = sorted(PACKAGE.glob("*.py"))


@pytest.mark.parametrize("path", SOURCES, ids=lambda path: path.name)
def test_every_import_resolves_to_something_real(path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                importlib.import_module(alias.name)
        elif isinstance(node, ast.ImportFrom):
            name = f"cybersim.{node.module}" if node.level else node.module
            module = importlib.import_module(name)
            assert all(hasattr(module, alias.name) for alias in node.names), (path.name, name)


@pytest.mark.parametrize("path", SOURCES, ids=lambda path: path.name)
def test_source_has_no_comments_or_docstrings(path):
    text = path.read_text(encoding="utf-8")
    assert not [t for t in tokenize.generate_tokens(io.StringIO(text).readline) if t.type == tokenize.COMMENT]
    tree = ast.parse(text)
    holders = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    assert not [n for n in ast.walk(tree) if isinstance(n, holders) and ast.get_docstring(n)]


def command(tmp_path, *arguments):
    environment = {"XDG_DATA_HOME": str(tmp_path), "LOCALAPPDATA": str(tmp_path), "PYTHONPATH": str(PACKAGE.parent)}
    return subprocess.run(
        [sys.executable, "-m", "cybersim.main", *arguments], capture_output=True, text=True, timeout=60, env=environment
    )


def test_headless_command_prints_a_report(tmp_path):
    result = command(tmp_path, "--headless", "--steps", "10")
    assert result.returncode == 0
    assert set(json.loads(result.stdout)) == {"episode", "paths", "metrics"}


def test_command_failure_is_short_and_private(tmp_path):
    missing = tmp_path / "private-name.json"
    result = command(tmp_path, "--headless", "--scenario", str(missing))
    assert result.returncode == 1
    assert "Traceback" not in result.stderr
    assert "private-name" not in result.stderr


@settings(max_examples=100, deadline=None)
@given(st.binary(max_size=512))
def test_simulated_packets_round_trip(payload):
    data = encode_simulated_packet(PacketRecord(source="a", destination="b", payload=payload))
    assert parse_simulated_packet(data) == payload


@settings(max_examples=200, deadline=None)
@given(st.binary(max_size=2048))
def test_packet_parser_survives_noise(data):
    try:
        payload = parse_simulated_packet(data)
    except ValueError:
        return
    assert len(payload) <= 512
