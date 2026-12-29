import argparse
import json
import os
import sys
from pathlib import Path

from .diagnostics import configure_logging, log_failure
from .engine import Engine
from .models import Config, Verification
from .strategies import available


def data_path() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share")))
    return base / "cyberspace-sim" / "episodes.sqlite3"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Autonomous cyberspace simulator")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--headless", action="store_true", help="run once and print JSON")
    mode.add_argument("--web", action="store_true", help="serve the browser console")
    parser.add_argument("--scenario", type=Path)
    parser.add_argument("--steps", type=int, default=24)
    parser.add_argument("--agents", type=int, default=3)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--strategy", choices=[info.name for info in available()], default="cooperative")
    parser.add_argument("--verification", choices=[item.value for item in Verification], default="evidence")
    parser.add_argument("--faulty", type=int, default=0, help="agents given an unreliable sensor")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8086)
    parser.add_argument("--allowed-host", action="append", default=[], help="public host name behind a proxy")
    return parser


def run(args: argparse.Namespace) -> int:
    if args.web:
        from .web import serve

        return serve(data_path(), args.host, args.port, args.allowed_host)
    config = Config(
        steps=args.steps,
        agents=args.agents,
        seed=args.seed,
        strategy=args.strategy,
        verification=Verification(args.verification),
        faulty_agents=args.faulty,
    )
    if not args.headless:
        from .gui import launch

        return int(launch(data_path(), args.scenario))
    result = Engine(config, data_path(), args.scenario).run()
    if result is None:
        raise RuntimeError("Simulation produced no result")
    _, findings, metrics, episode = result
    report = {
        "episode": episode,
        "paths": [finding.model_dump() for finding in findings],
        "metrics": [metric.model_dump() for metric in metrics],
    }
    print(json.dumps(report, indent=2))
    return 0


def main() -> None:
    args = build_parser().parse_args()
    configure_logging()
    try:
        code = run(args)
    except Exception as error:
        reference = log_failure("run_failed", error)
        print(
            f"Simulation failed. Verify the options, scenario and dependencies. Reference {reference}.",
            file=sys.stderr,
        )
        code = 1
    raise SystemExit(code)


if __name__ == "__main__":
    main()
