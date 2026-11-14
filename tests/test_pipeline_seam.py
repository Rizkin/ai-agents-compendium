"""C-13 seam tests: the `compendium run` CLI against the fake route in
tests/pipeline_fake_route.py. Synthetic fixtures only."""

import itertools
import json
import subprocess
import sys
import time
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


def run_cli_subprocess(stage, routes, pool_cfg):
    script = Path(__file__).resolve().parent / "pipeline_fixtures.py"
    return subprocess.Popen(
        [
            sys.executable,
            str(script),
            "run",
            "--stage",
            stage,
            "--routes",
            str(routes),
            "--pool-config",
            str(pool_cfg),
        ],
    )


def test_rerun_skips_done_jobs(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("FAKE_ROUTE_RECORD", str(tmp_path / "argv.jsonl"))
    routes = make_routes(tmp_path)
    pool_cfg = make_pool_config(tmp_path)
    store = make_store(tmp_path)
    for n in range(2):
        store.enqueue(
            stage="s1",
            job_type="synth",
            prompt_version="v1",
            prompt=f"@OK@ synthetic job {n}",
            inputs={"n": n},
        )
    from compendium.pipeline.cli import main

    assert main(["run", "--stage", "s1", "--routes", str(routes),
                 "--pool-config", str(pool_cfg)]) == 0
    (tmp_path / "argv.jsonl").unlink()
    assert main(["run", "--stage", "s1", "--routes", str(routes),
                 "--pool-config", str(pool_cfg)]) == 0
    assert read_argv_records(tmp_path) == []
    assert store.counts("s1")["done"] == 2


def test_prompt_over_128kb_reaches_fake_through_stdin(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("FAKE_ROUTE_RECORD", str(tmp_path / "argv.jsonl"))
    routes = make_routes(tmp_path)
    pool_cfg = make_pool_config(tmp_path)
    store = make_store(tmp_path)
    padding = "x" * (128 * 1024)
    key = store.enqueue(
        stage="s1",
        job_type="synth",
        prompt_version="v1",
        prompt=f"@OK@ big synthetic job\n{padding}",
        inputs={"n": 1},
    )
    from compendium.pipeline.cli import main

    assert main(["run", "--stage", "s1", "--routes", str(routes),
                 "--pool-config", str(pool_cfg)]) == 0
    assert store.counts("s1")["done"] == 1
    output = json.loads(store.output(key))
    assert output["prompt_chars"] == 128 * 1024 + len("@OK@ big synthetic job\n")
    for record in read_argv_records(tmp_path):
        for part in record["argv"]:
            assert padding not in part


def test_per_route_concurrency_never_exceeds_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("FAKE_ROUTE_RECORD", str(tmp_path / "argv.jsonl"))
    monkeypatch.setenv("FAKE_CONCURRENCY_FILE", str(tmp_path / "concurrency.json"))
    monkeypatch.setenv("FAKE_SLEEP_S", "0.2")
    routes = make_routes(tmp_path)
    pool_cfg = make_pool_config(tmp_path, max_concurrency=2)
    store = make_store(tmp_path)
    for n in range(8):
        store.enqueue(
            stage="s1",
            job_type="synth",
            prompt_version="v1",
            prompt=f"@OK@ synthetic job {n}",
            inputs={"n": n},
        )
    from compendium.pipeline.cli import main

    assert main(["run", "--stage", "s1", "--routes", str(routes),
                 "--pool-config", str(pool_cfg)]) == 0
    assert store.counts("s1")["done"] == 8
    state = json.loads((tmp_path / "concurrency.json").read_text())
    assert state["max"] == 2


def test_token_bucket_spaces_calls(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("FAKE_ROUTE_RECORD", str(tmp_path / "argv.jsonl"))
    routes = make_routes(tmp_path)
    pool_cfg = make_pool_config(tmp_path, token_rate=2.0, burst=1)
    store = make_store(tmp_path)
    for n in range(4):
        store.enqueue(
            stage="s1",
            job_type="synth",
            prompt_version="v1",
            prompt=f"@OK@ synthetic job {n}",
            inputs={"n": n},
        )
    from compendium.pipeline.cli import main

    assert main(["run", "--stage", "s1", "--routes", str(routes),
                 "--pool-config", str(pool_cfg)]) == 0
    records = read_argv_records(tmp_path)
    assert len(records) == 4
    stamps = sorted(record["t"] for record in records)
    gaps = [b - a for a, b in itertools.pairwise(stamps)]
    assert min(gaps) >= 0.45
    assert stamps[-1] - stamps[0] >= 1.4


def test_killed_run_resumes_without_loss_or_double_run(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("FAKE_ROUTE_RECORD", str(tmp_path / "argv.jsonl"))
    monkeypatch.setenv("FAKE_SLEEP_S", "0.5")
    routes = make_routes(tmp_path)
    pool_cfg = make_pool_config(tmp_path, max_concurrency=1)
    store = make_store(tmp_path)
    for n in range(5):
        store.enqueue(
            stage="s1",
            job_type="synth",
            prompt_version="v1",
            prompt=f"@OK@ synthetic job {n}",
            inputs={"n": n},
        )
    proc = run_cli_subprocess("s1", routes, pool_cfg)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if len(read_argv_records(tmp_path)) >= 2:
            break
        time.sleep(0.05)
    time.sleep(0.1)
    proc.kill()
    proc.wait()
    mid = store.counts("s1")
    assert 1 <= mid["done"] < 5
    from compendium.pipeline.cli import main

    assert main(["run", "--stage", "s1", "--routes", str(routes),
                 "--pool-config", str(pool_cfg)]) == 0
    final = store.counts("s1")
    assert final["done"] == 5
    assert final["queued"] == 0
    assert final["running"] == 0
    resumed_after_done = len(read_argv_records(tmp_path))
    assert main(["run", "--stage", "s1", "--routes", str(routes),
                 "--pool-config", str(pool_cfg)]) == 0
    assert len(read_argv_records(tmp_path)) == resumed_after_done
