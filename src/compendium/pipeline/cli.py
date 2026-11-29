"""CLI (spec 4.3): `compendium run` and `compendium status`."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from compendium.config import data_root, status_note_path
from compendium.lanes import RealClock
from compendium.pipeline.pool import Pool, load_pool_config
from compendium.pipeline.queue import JobStore
from compendium.pipeline.runner import Runner
from compendium.routes import SubprocessProbeRunner, load_routes

REPO_CONFIG_DIR = Path(__file__).resolve().parents[3] / "config"
DEFAULT_ROUTES = REPO_CONFIG_DIR / "routes.toml"
DEFAULT_POOL_CONFIG = REPO_CONFIG_DIR / "pool.toml"
STOP_FLAG = "_stop"


def stop_flag_path() -> Path:
    return data_root() / "pipeline" / STOP_FLAG


def main(argv=None, clock=None, route_runner=None) -> int:
    parser = argparse.ArgumentParser(prog="compendium")
    sub = parser.add_subparsers(dest="command", required=True)
    run_parser = sub.add_parser(
        "run", help="run the queued jobs of a stage, then write its gate file"
    )
    run_parser.add_argument("--stage", help="stage name (gate file id)")
    run_parser.add_argument(
        "--sample", action="store_true", help="run only the sample set"
    )
    run_parser.add_argument(
        "--stop",
        action="store_true",
        help="write the stop flag; running jobs finish, a later run resumes",
    )
    run_parser.add_argument("--routes", type=Path, default=DEFAULT_ROUTES)
    run_parser.add_argument("--pool-config", type=Path, default=DEFAULT_POOL_CONFIG)
    status_parser = sub.add_parser(
        "status", help="print per-stage counts, quota pauses and ETA"
    )
    status_parser.add_argument("--routes", type=Path, default=DEFAULT_ROUTES)
    status_parser.add_argument("--pool-config", type=Path, default=DEFAULT_POOL_CONFIG)
    args = parser.parse_args(argv)
    clock = clock or RealClock()

    if args.command == "status":
        store = JobStore(data_root() / "jobs.sqlite", clock)
        from compendium.pipeline.runner import status_text

        print(status_text(store))
        return 0

    if args.stop:
        flag = stop_flag_path()
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.write_text("", encoding="utf-8")
        return 0
    if not args.stage:
        parser.error("run needs --stage (or --stop)")

    routes = load_routes(args.routes)
    config = load_pool_config(args.pool_config)
    store = JobStore(data_root() / "jobs.sqlite", clock)

    flag = stop_flag_path()
    if flag.exists():
        flag.unlink()
    pool = Pool(
        routes, config, route_runner or SubprocessProbeRunner(), clock, store=store
    )
    runner = Runner(
        store,
        pool,
        clock,
        args.stage,
        sample_only=args.sample,
        stop_path=flag,
        status_path=status_note_path(),
    )
    runner.run()
    if runner.blocked:
        print(f"blocked: {runner.blocked}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
