"""C-13 seam tests: the `compendium run` CLI against the fake route in
tests/pipeline_fake_route.py. Synthetic fixtures only."""

import json
import sys
from pathlib import Path

import pipeline_fixtures  # noqa: F401  registers the synthetic "synth" validator
from compendium.lanes import RealClock
from compendium.pipeline.queue import JobStore

FAKE_ROUTE = Path(__file__).resolve().parent / "pipeline_fake_route.py"
REPO = Path(__file__).resolve().parents[1]

ROUTE_ENTRY = '''
[NAME]
name = "NAME"
argv = ARGV
model = "synthetic"
stdin_prompt = true
tools_off = TOOLS
single_turn = true
auth_mode = "synthetic"
env_allow = ["FAKE_ROUTE_RECORD", "FAKE_SLEEP_S", "FAKE_CONCURRENCY_FILE", "FAKE_CALLS_FILE", "FAKE_QUOTA_MAX"]
sandbox = SANDBOX
quota_pattern = "usage limit"
reset_pattern = "resets?\\\\s+(?:at\\\\s+)?(\\\\d{1,2}:\\\\d{2})"
available = true
notes = "synthetic fixture"
'''

POOL_CONFIG = '''worker_routes = ROUTES

[pool]
workers = 16

[defaults]
max_concurrency = MAXCONC
tokens_per_second = TOKENRATE
bucket_capacity = BURST
timeout_s = 60.0
quota_pause_default_s = 900.0

[escalation]
route = "opus"
job_type = "escalation"
'''


def route_argv(name):
    argv = [sys.executable, "-I", str(FAKE_ROUTE)]
    if name == "opus":
        argv.append("--opus")
    return argv


def make_routes(tmp_path, worker_names=("haiku",), tools_off="true", sandbox='""'):
    blocks = []
    for name in [*worker_names, "opus"]:
        blocks.append(
            ROUTE_ENTRY.replace("NAME", name)
            .replace("ARGV", json.dumps(route_argv(name)))
            .replace("TOOLS", tools_off)
            .replace("SANDBOX", sandbox)
        )
    path = tmp_path / "routes.toml"
    path.write_text("\n".join(blocks))
    return path


def make_pool_config(
    tmp_path,
    worker_routes=("haiku",),
    max_concurrency=2,
    token_rate=100.0,
    burst=100,
):
    text = (
        POOL_CONFIG.replace("ROUTES", json.dumps(list(worker_routes)))
        .replace("MAXCONC", str(max_concurrency))
        .replace("TOKENRATE", str(token_rate))
        .replace("BURST", str(burst))
    )
    path = tmp_path / "pool.toml"
    path.write_text(text)
    return path


def make_store(tmp_path):
    data = tmp_path / "data"
    (data / "gates").mkdir(parents=True, exist_ok=True)
    return JobStore(data / "jobs.sqlite", RealClock())


def read_argv_records(tmp_path):
    path = tmp_path / "argv.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_run_stage_processes_queued_jobs_and_writes_gate(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("FAKE_ROUTE_RECORD", str(tmp_path / "argv.jsonl"))
    routes = make_routes(tmp_path)
    pool_cfg = make_pool_config(tmp_path)
    store = make_store(tmp_path)
    for n in range(3):
        store.enqueue(
            stage="s1",
            job_type="synth",
            prompt_version="v1",
            prompt=f"@OK@ synthetic job {n}",
            inputs={"n": n},
        )
    from compendium.pipeline.cli import main

    exit_code = main(
        ["run", "--stage", "s1", "--routes", str(routes), "--pool-config", str(pool_cfg)]
    )
    assert exit_code == 0
    assert store.counts("s1")["done"] == 3
    gate = json.loads((tmp_path / "data" / "gates" / "s1.json").read_text())
    assert gate["status"] == "PASS"
    records = read_argv_records(tmp_path)
    assert len(records) == 3
    for record in records:
        for part in record["argv"]:
            assert "@OK@" not in part
