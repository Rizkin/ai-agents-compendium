"""C-13 seam tests: the `compendium run` CLI against the fake route in
tests/pipeline_fake_route.py. Synthetic fixtures only."""

import itertools
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pipeline_fake_route
import pipeline_fixtures  # noqa: F401  registers the synthetic "synth" validator
from compendium.lanes import RealClock, RunResult, parse_reset_time
from compendium.pipeline.pool import Pool
from compendium.pipeline.queue import JobStore, job_key
from fakes import FakeClock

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
    elif name == "glm":
        argv.append("--glm")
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
    opus_max_concurrency=None,
    workers=16,
):
    pool_table = f"[pool]\nworkers = {workers}\n\n" if workers is not None else ""
    text = (
        POOL_CONFIG.replace("ROUTES", json.dumps(list(worker_routes)))
        .replace("MAXCONC", str(max_concurrency))
        .replace("TOKENRATE", str(token_rate))
        .replace("BURST", str(burst))
        .replace("[pool]\nworkers = 16\n\n", pool_table)
    )
    if opus_max_concurrency is not None:
        text += f"\n[route.opus]\nmax_concurrency = {opus_max_concurrency}\n"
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


def test_default_pool_config_exists_and_loads_with_conservative_defaults():
    from compendium.pipeline import cli
    from compendium.pipeline.pool import load_pool_config
    from compendium.routes import load_routes

    assert cli.DEFAULT_POOL_CONFIG.exists()
    config = load_pool_config(cli.DEFAULT_POOL_CONFIG)
    assert config.worker_routes
    assert config.defaults.max_concurrency <= 2
    assert config.defaults.bucket_capacity >= 1
    assert config.escalation_route == "opus"
    route_names = set(load_routes(cli.DEFAULT_ROUTES))
    assert set(config.worker_routes) <= route_names
    assert config.escalation_route in route_names


def test_status_prints_per_stage_counts(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    routes = make_routes(tmp_path)
    pool_cfg = make_pool_config(tmp_path)
    store = make_store(tmp_path)
    store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                  prompt="@OK@ synthetic job", inputs={"n": 1})
    store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                  prompt="@OK@ synthetic job 2", inputs={"n": 2})
    from compendium.pipeline.cli import main

    assert main(["status", "--routes", str(routes),
                 "--pool-config", str(pool_cfg)]) == 0
    out = capsys.readouterr().out
    assert "s1: done 0/2" in out
    assert "queued 2" in out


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


class SlowFakeClock(FakeClock):
    """Fake clock whose sleeps also consume scaled real time, so real-time
    file mtimes can be asserted against fake-clock durations."""

    scale = 0.001

    def sleep(self, seconds):
        super().sleep(seconds)
        time.sleep(seconds * self.scale)


def test_status_note_is_rewritten_while_a_route_call_blocks(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    clock = SlowFakeClock()
    routes = make_routes(tmp_path, worker_names=("haiku",))
    pool_cfg = make_pool_config(tmp_path, worker_routes=("haiku",), max_concurrency=1)
    store = make_store(tmp_path)
    store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                  prompt="@OK@ slow synthetic job", inputs={"n": 1})
    status_path = tmp_path / "status.md"
    mtimes = []

    class SlowRouteRunner:
        def run(self, cmd, cwd, env=None, timeout=None, stdin_text=None):
            deadline = time.monotonic() + 5
            while not status_path.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert status_path.exists(), "no status note was written before dispatch"
            mtimes.append(status_path.stat().st_mtime_ns)
            clock.sleep(400.0)
            mtimes.append(status_path.stat().st_mtime_ns)
            return RunResult(
                returncode=0,
                stdout=json.dumps({"answer": "ok", "prompt_chars": len(stdin_text or "")}),
            )

    route_runner = SlowRouteRunner()
    from compendium.pipeline.pool import Pool, load_pool_config
    from compendium.pipeline.runner import Runner
    from compendium.routes import load_routes

    pool = Pool(load_routes(routes), load_pool_config(pool_cfg), route_runner,
                clock, store=store)
    runner = Runner(store, pool, clock, "s1", status_path=status_path,
                    status_interval_s=100.0)
    runner.run()
    assert store.counts("s1")["done"] == 1
    assert len(mtimes) == 2
    assert mtimes[1] > mtimes[0], (
        "the status note was not rewritten while the route call was in flight"
    )


class ScriptedRouteRunner:
    """In-process stand-in for the route process boundary; the haiku route hits
    its quota on the first call, every other call is a valid reply."""

    def __init__(self, clock):
        self.clock = clock
        self.calls = []

    def run(self, cmd, cwd, env=None, timeout=None, stdin_text=None):
        self.calls.append({"route": "glm" if "--glm" in cmd else "haiku",
                           "t": self.clock.now(), "stdin": stdin_text, "cmd": cmd})
        self.clock.sleep(10.0)
        prompt = stdin_text or ""
        if self.calls[-1]["route"] == "haiku" and "@QUOTA@" in prompt and len(
            [c for c in self.calls if c["route"] == "haiku"]
        ) == 1:
            return RunResult(returncode=0, stdout="usage limit reached. plan resets at 03:00")
        return RunResult(
            returncode=0,
            stdout=json.dumps({"answer": "ok", "prompt_chars": len(prompt)}),
        )


class FakeRouteRunner:
    """Marker-driven in-process route boundary: invalid replies from routes in
    bad_routes, the opus route returns the decision picked by prompt marker."""

    def __init__(self, clock, bad_routes=("haiku",), opus_reply=None):
        self.clock = clock
        self.calls = []
        self.bad_routes = set(bad_routes)
        self.opus_reply = opus_reply

    def run(self, cmd, cwd, env=None, timeout=None, stdin_text=None):
        route = "opus" if "--opus" in cmd else ("glm" if "--glm" in cmd else "haiku")
        self.calls.append({"route": route, "t": self.clock.now(), "prompt": stdin_text})
        self.clock.sleep(1.0)
        prompt = stdin_text or ""
        if route == "opus":
            stdout = self.opus_reply
            if stdout is None:
                if "@OPUS_ACCEPT@" in prompt:
                    stdout = pipeline_fake_route.ACCEPT
                elif "@OPUS_REPROMPT@" in prompt:
                    stdout = pipeline_fake_route.RE_PROMPT
                else:
                    stdout = pipeline_fake_route.UNRESOLVED
            return RunResult(returncode=0, stdout=stdout)
        if "@RETRY_OK@" in prompt:
            return RunResult(
                returncode=0,
                stdout=json.dumps({"answer": "ok", "prompt_chars": len(prompt)}),
            )
        if "@INVALID@" in prompt and route in self.bad_routes:
            return RunResult(returncode=0, stdout=pipeline_fake_route.INVALID)
        return RunResult(
            returncode=0,
            stdout=json.dumps({"answer": "ok", "prompt_chars": len(prompt)}),
        )


def run_pipeline(store, tmp_path, worker_routes, runner, clock=None, sample=False):
    from compendium.pipeline.cli import main

    routes = make_routes(tmp_path, worker_names=worker_routes)
    pool_cfg = make_pool_config(tmp_path, worker_routes=worker_routes)
    argv = ["run", "--stage", "s1", "--routes", str(routes),
            "--pool-config", str(pool_cfg)]
    if sample:
        argv.append("--sample")
    exit_code = main(argv, clock=clock or FakeClock(), route_runner=runner)
    return exit_code


def test_invalid_reply_retried_once_on_alternate_route(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    store = make_store(tmp_path)
    key = store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                        prompt="@INVALID@ synthetic job", inputs={"n": 1})
    runner = FakeRouteRunner(FakeClock(), bad_routes=("haiku",))
    assert run_pipeline(store, tmp_path, ("haiku", "glm"), runner) == 0
    assert store.counts("s1")["done"] == 1
    assert store.job_route(key) == "glm"
    assert store.attempts(key) == 1
    routes_tried = [c["route"] for c in runner.calls]
    assert routes_tried == ["haiku", "glm"]


def test_two_route_failures_escalate_to_opus_accept_fixed(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    store = make_store(tmp_path)
    key = store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                        prompt="@INVALID@ @OPUS_ACCEPT@ synthetic job", inputs={"n": 1})
    runner = FakeRouteRunner(FakeClock(), bad_routes=("haiku", "glm"))
    assert run_pipeline(store, tmp_path, ("haiku", "glm"), runner) == 0
    assert store.counts("s1")["done"] == 1
    output = json.loads(store.output(key))
    assert output == {"answer": "ok", "prompt_chars": 42}
    assert store.attempts(key) == 2
    assert [c["route"] for c in runner.calls] == ["haiku", "glm", "opus"]


def test_opus_re_prompt_decision_requeues_with_stated_change(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    store = make_store(tmp_path)
    key = store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                        prompt="@INVALID@ @OPUS_REPROMPT@ synthetic job",
                        inputs={"n": 1})
    runner = FakeRouteRunner(
        FakeClock(), bad_routes=("haiku", "glm"),
        opus_reply=pipeline_fake_route.RE_PROMPT,
    )
    assert run_pipeline(store, tmp_path, ("haiku", "glm"), runner) == 0
    assert store.counts("s1")["done"] == 1
    assert "@RETRY_OK@" in store.prompt(key)
    assert store.reprompts(key) == 1
    assert store.attempts(key) == 0


def test_opus_unresolved_decision_counts_and_gate_fails(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    store = make_store(tmp_path)
    key = store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                        prompt="@INVALID@ @OPUS_UNRESOLVED@ synthetic job",
                        inputs={"n": 1})
    runner = FakeRouteRunner(FakeClock(), bad_routes=("haiku", "glm"))
    assert run_pipeline(store, tmp_path, ("haiku", "glm"), runner) == 0
    counts = store.counts("s1")
    assert counts["unresolved"] == 1
    assert store.state(key) == "unresolved"
    gate = json.loads((tmp_path / "data" / "gates" / "s1.json").read_text())
    assert gate["status"] == "FAIL"
    assert gate["counts"]["unresolved"] == 1


def test_invalid_decision_schema_becomes_unresolved(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    store = make_store(tmp_path)
    key = store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                        prompt="@INVALID@ synthetic job", inputs={"n": 1})
    runner = FakeRouteRunner(FakeClock(), bad_routes=("haiku", "glm"),
                             opus_reply='{"decision": "maybe"}')
    assert run_pipeline(store, tmp_path, ("haiku", "glm"), runner) == 0
    assert store.state(key) == "unresolved"
    assert "schema" in store.errors(key)


def test_no_alternate_route_skips_retry_and_goes_to_opus(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    store = make_store(tmp_path)
    key = store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                        prompt="@INVALID@ @OPUS_ACCEPT@ synthetic job",
                        inputs={"n": 1})
    runner = FakeRouteRunner(FakeClock(), bad_routes=("haiku",))
    assert run_pipeline(store, tmp_path, ("haiku",), runner) == 0
    assert store.counts("s1")["done"] == 1
    assert "alternate route skipped" in store.errors(key)
    assert [c["route"] for c in runner.calls] == ["haiku", "opus"]


def test_quota_reply_pauses_route_until_reset_and_other_route_keeps_working(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    clock = FakeClock()
    routes = make_routes(tmp_path, worker_names=("haiku", "glm"))
    pool_cfg = make_pool_config(tmp_path, worker_routes=("haiku", "glm"))
    store = make_store(tmp_path)
    store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                  prompt="@QUOTA@ synthetic job", inputs={"n": 1})
    store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                  prompt="@OK@ healthy synthetic job", inputs={"n": 2})
    reset = parse_reset_time("usage limit reached. plan resets at 03:00", clock.now())
    from compendium.pipeline.cli import main

    runner = ScriptedRouteRunner(clock)
    exit_code = main(
        ["run", "--stage", "s1", "--routes", str(routes), "--pool-config", str(pool_cfg)],
        clock=clock,
        route_runner=runner,
    )
    assert exit_code == 0
    assert store.counts("s1")["done"] == 2
    assert store.job_route(job_key("synth", "v1", {"n": 1})) == "glm"
    assert store.attempts(job_key("synth", "v1", {"n": 1})) == 0
    assert store.route_pause("haiku") == reset
    haiku_calls = [c for c in runner.calls if c["route"] == "haiku"]
    glm_calls = [c for c in runner.calls if c["route"] == "glm"]
    assert len(haiku_calls) == 1
    assert haiku_calls[0]["t"] < reset
    assert glm_calls
    assert all(c["t"] < reset for c in glm_calls)


def test_paused_route_stays_silent_until_reset_time(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    clock = FakeClock()
    routes = make_routes(tmp_path, worker_names=("haiku",))
    pool_cfg = make_pool_config(tmp_path, worker_routes=("haiku",))
    store = make_store(tmp_path)
    for n in range(2):
        store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                      prompt="@QUOTA@ synthetic job", inputs={"n": n})
    reset = parse_reset_time("usage limit reached. plan resets at 03:00", clock.now())
    from compendium.pipeline.cli import main

    runner = ScriptedRouteRunner(clock)
    exit_code = main(
        ["run", "--stage", "s1", "--routes", str(routes), "--pool-config", str(pool_cfg)],
        clock=clock,
        route_runner=runner,
    )
    assert exit_code == 0
    assert store.counts("s1")["done"] == 2
    haiku_calls = [c for c in runner.calls if c["route"] == "haiku"]
    assert len(haiku_calls) == 3
    assert haiku_calls[0]["t"] < reset
    assert all(call["t"] >= reset for call in haiku_calls[1:])
    assert all(store.attempts(job_key("synth", "v1", {"n": n})) == 0 for n in range(2))


def test_crash_in_retry_state_is_resumed(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    store = make_store(tmp_path)
    key = store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                        prompt="@INVALID@ synthetic job", inputs={"n": 1})
    store.record_failure(key, "haiku", ("no JSON object in route reply",))
    assert store.state(key) == "retry"
    runner = FakeRouteRunner(FakeClock(), bad_routes=())
    assert run_pipeline(store, tmp_path, ("haiku", "glm"), runner) == 0
    assert store.counts("s1")["done"] == 1
    assert store.state(key) == "done"


def test_crash_in_escalated_state_is_resumed(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    store = make_store(tmp_path)
    key = store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                        prompt="@INVALID@ @OPUS_ACCEPT@ synthetic job",
                        inputs={"n": 1})
    store.mark_escalated(key)
    assert store.state(key) == "escalated"
    runner = FakeRouteRunner(FakeClock(), bad_routes=("haiku", "glm"))
    assert run_pipeline(store, tmp_path, ("haiku", "glm"), runner) == 0
    assert store.counts("s1")["done"] == 1
    assert store.state(key) == "done"


class OpusConcurrencyProbe(FakeRouteRunner):
    """Counts overlapping opus calls in real time; the opus call holds the
    route for 31 fake seconds, so a second caller must wait for the slot."""

    def __init__(self, clock, **kwargs):
        super().__init__(clock, **kwargs)
        self._lock = threading.Lock()
        self._concurrent = 0
        self.max_concurrent = 0

    def run(self, cmd, cwd, env=None, timeout=None, stdin_text=None):
        opus = "--opus" in cmd
        if opus:
            with self._lock:
                self._concurrent += 1
                self.max_concurrent = max(self.max_concurrent, self._concurrent)
        try:
            if opus:
                self.clock.sleep(31.0)
            return super().run(cmd, cwd, env, timeout, stdin_text)
        finally:
            if opus:
                with self._lock:
                    self._concurrent -= 1


def test_escalation_calls_respect_the_route_concurrency_cap(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    store = make_store(tmp_path)
    for n in range(2):
        store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                      prompt=f"@INVALID@ @OPUS_ACCEPT@ synthetic job {n}",
                      inputs={"n": n})
    runner = OpusConcurrencyProbe(FakeClock(), bad_routes=("haiku", "glm"))
    routes = make_routes(tmp_path, worker_names=("haiku", "glm"))
    pool_cfg = make_pool_config(
        tmp_path, worker_routes=("haiku", "glm"), opus_max_concurrency=1
    )
    from compendium.pipeline.cli import main

    assert main(["run", "--stage", "s1", "--routes", str(routes),
                 "--pool-config", str(pool_cfg)],
                clock=FakeClock(), route_runner=runner) == 0
    assert store.counts("s1")["done"] == 2
    opus_calls = [c for c in runner.calls if c["route"] == "opus"]
    assert len(opus_calls) == 2
    assert opus_calls[0]["t"] + 31.0 <= opus_calls[1]["t"], (
        "the second escalation must wait for the slot instead of bypassing the cap"
    )
    assert runner.max_concurrent == 1, (
        f"opus calls overlapped: max_concurrent={runner.max_concurrent}"
    )


class SlotReleasingClock(FakeClock):
    """Fake clock that frees a pre-taken route slot once the fake clock has
    run far enough, so a slot wait driven by the clock can be tested."""

    def __init__(self):
        super().__init__()
        self.release_state = None
        self.release_at = None
        self.released = False

    def sleep(self, seconds):
        super().sleep(seconds)
        if (
            not self.released
            and self.release_at is not None
            and self.now() >= self.release_at
        ):
            self.released = True
            self.release_state.give_slot()


def test_a_31s_slot_wait_ends_escalated_not_unresolved(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    clock = SlotReleasingClock()
    store = make_store(tmp_path)
    key = store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                        prompt="@INVALID@ @OPUS_ACCEPT@ synthetic job",
                        inputs={"n": 1})
    from compendium.pipeline.pool import Pool, load_pool_config
    from compendium.pipeline.runner import Runner
    from compendium.routes import load_routes

    routes_path = make_routes(tmp_path, worker_names=("haiku", "glm"))
    pool_cfg = load_pool_config(make_pool_config(
        tmp_path, worker_routes=("haiku", "glm"), opus_max_concurrency=1
    ))
    route_runner = FakeRouteRunner(clock, bad_routes=("haiku", "glm"))
    pool = Pool(load_routes(routes_path), pool_cfg, route_runner, clock, store=store)
    assert pool.states["opus"].take_slot()
    clock.release_state = pool.states["opus"]
    clock.release_at = clock.now() + 33.0
    Runner(store, pool, clock, "s1", status_path=None).run()
    release_at = clock.release_at
    assert store.state(key) != "unresolved", store.errors(key)
    assert store.state(key) == "done"
    opus_calls = [c for c in route_runner.calls if c["route"] == "opus"]
    assert len(opus_calls) == 1
    assert opus_calls[0]["t"] >= release_at
    assert "capacity" not in (store.errors(key) or "")


def test_escalation_during_a_quota_pause_is_decided_after_the_reset(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    clock = FakeClock()
    store = make_store(tmp_path)
    key = store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                        prompt="@INVALID@ @OPUS_ACCEPT@ synthetic job",
                        inputs={"n": 1})
    from compendium.pipeline.pool import Pool, load_pool_config
    from compendium.pipeline.runner import Runner
    from compendium.routes import load_routes

    routes_path = make_routes(tmp_path, worker_names=("haiku", "glm"))
    pool_cfg = load_pool_config(make_pool_config(tmp_path, worker_routes=("haiku", "glm")))
    route_runner = FakeRouteRunner(clock, bad_routes=("haiku", "glm"))
    pool = Pool(load_routes(routes_path), pool_cfg, route_runner, clock, store=store)
    reset = clock.now() + 1000.0
    pool.note_quota("opus", reset)
    Runner(store, pool, clock, "s1", status_path=None).run()
    assert store.state(key) != "unresolved", store.errors(key)
    assert store.state(key) == "done"
    opus_calls = [c for c in route_runner.calls if c["route"] == "opus"]
    assert len(opus_calls) == 1
    assert opus_calls[0]["t"] >= reset, (
        "the escalation call must not run during the route's pause"
    )


def test_escalation_waits_out_the_pause_and_respects_the_cap(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    clock = FakeClock()
    store = make_store(tmp_path)
    for n in range(2):
        store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                      prompt=f"@INVALID@ @OPUS_ACCEPT@ synthetic job {n}",
                      inputs={"n": n})
    from compendium.pipeline.pool import Pool, load_pool_config
    from compendium.pipeline.runner import Runner
    from compendium.routes import load_routes

    routes_path = make_routes(tmp_path, worker_names=("haiku", "glm"))
    pool_cfg = load_pool_config(make_pool_config(
        tmp_path, worker_routes=("haiku", "glm"), opus_max_concurrency=1
    ))
    route_runner = OpusConcurrencyProbe(clock, bad_routes=("haiku", "glm"))
    pool = Pool(load_routes(routes_path), pool_cfg, route_runner, clock, store=store)
    reset = clock.now() + 1000.0
    pool.note_quota("opus", reset)
    Runner(store, pool, clock, "s1", status_path=None).run()
    assert store.counts("s1")["unresolved"] == 0
    assert store.counts("s1")["done"] == 2
    opus_calls = [c for c in route_runner.calls if c["route"] == "opus"]
    assert len(opus_calls) == 2
    assert all(c["t"] >= reset for c in opus_calls), (
        "an escalation call must not run during the route's pause"
    )
    assert route_runner.max_concurrent == 1, (
        f"opus calls overlapped: max_concurrent={route_runner.max_concurrent}"
    )


class BlockingRouteRunner:
    """Route boundary that answers only when the test releases it."""

    def __init__(self, clock, release):
        self.clock = clock
        self.release = release
        self.calls = []

    def run(self, cmd, cwd, env=None, timeout=None, stdin_text=None):
        route = "opus" if "--opus" in cmd else ("glm" if "--glm" in cmd else "haiku")
        self.calls.append({"route": route, "prompt": stdin_text})
        self.release.wait(timeout=30)
        return RunResult(
            returncode=0,
            stdout=json.dumps({"answer": "ok", "prompt_chars": len(stdin_text or "")}),
        )


def test_second_runner_does_not_requeue_a_live_runners_job(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    clock = FakeClock()
    routes = make_routes(tmp_path, worker_names=("haiku",))
    pool_cfg = make_pool_config(tmp_path, worker_routes=("haiku",), max_concurrency=1)
    store = make_store(tmp_path)
    live_key = store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                             prompt="@OK@ live runner job", inputs={"n": 1})
    store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                  prompt="@OK@ other job", inputs={"n": 2})
    from compendium.pipeline.cli import main

    argv = ["run", "--stage", "s1", "--routes", str(routes),
            "--pool-config", str(pool_cfg)]
    release = threading.Event()
    runner_a = BlockingRouteRunner(clock, release)
    thread_a = threading.Thread(
        target=main, args=(argv, clock, runner_a), daemon=True
    )
    thread_a.start()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if store.state(live_key) == "running":
            break
        time.sleep(0.02)
    assert store.state(live_key) == "running"

    runner_b = BlockingRouteRunner(clock, threading.Event())
    runner_b.release.set()
    exit_code = main(argv, clock=clock, route_runner=runner_b)
    assert exit_code == 0

    assert store.state(live_key) == "running", (
        "a second runner must not requeue a live runner's claimed job"
    )
    assert runner_b.calls[0]["prompt"] == "@OK@ other job"
    release.set()
    thread_a.join(timeout=30)
    assert not thread_a.is_alive()
    assert store.counts("s1")["done"] == 2
    done_routes = {runner_a.calls[0]["prompt"], runner_b.calls[0]["prompt"]}
    assert done_routes == {"@OK@ live runner job", "@OK@ other job"}


def test_recovery_is_scoped_to_the_started_stage(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    clock = FakeClock()
    store = make_store(tmp_path)
    s1_key = store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                           prompt="@OK@ s1 job", inputs={"n": 1})
    s2_key = store.enqueue(stage="s2", job_type="synth", prompt_version="v1",
                           prompt="@OK@ s2 job", inputs={"stage": "s2"})
    for key in (s1_key, s2_key):
        store._conn.execute(
            "UPDATE jobs SET state = 'running', owner = 'dead-run' WHERE key = ?",
            (key,),
        )
    store._conn.commit()
    store.register_run("dead-run", "s1")
    store.heartbeat_run("dead-run")
    store._conn.execute(
        "UPDATE runs SET heartbeat = ? WHERE run_id = 'dead-run'",
        (clock.now() - 10_000.0,),
    )
    store._conn.commit()

    assert store.recover_unfinished("s2") == 1
    assert store.state(s2_key) == "queued"
    assert store.state(s1_key) == "running"


def test_recovery_requeues_dead_run_rows_and_keeps_live_ones(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    clock = FakeClock()
    store = make_store(tmp_path)
    dead_key = store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                             prompt="@OK@ dead runner job", inputs={"n": 1})
    live_key = store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                             prompt="@OK@ live runner job", inputs={"n": 2})
    store.register_run("dead", "s1")
    store.register_run("live", "s1")
    store.claim_next("s1", owner="dead")
    store.claim_next("s1", owner="live")
    assert store.state(dead_key) == "running"
    assert store.state(live_key) == "running"
    store.heartbeat_run("live")
    store._conn.execute(
        "UPDATE runs SET heartbeat = ? WHERE run_id = 'dead'",
        (clock.now() - 10_000.0,),
    )
    store._conn.commit()

    assert store.recover_unfinished("s1") == 1
    assert store.state(dead_key) == "queued"
    assert store.state(live_key) == "running"


def test_restart_restores_a_persisted_quota_pause(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    clock = FakeClock()
    routes = make_routes(tmp_path, worker_names=("haiku",))
    pool_cfg = make_pool_config(tmp_path, worker_routes=("haiku",))
    store = make_store(tmp_path)
    reset = clock.now() + 500.0
    store.set_route_pause("haiku", reset)
    store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                  prompt="@OK@ synthetic job", inputs={"n": 1})
    from compendium.pipeline.cli import main

    runner = ScriptedRouteRunner(clock)
    assert main(
        ["run", "--stage", "s1", "--routes", str(routes),
         "--pool-config", str(pool_cfg)],
        clock=clock,
        route_runner=runner,
    ) == 0
    assert store.counts("s1")["done"] == 1
    haiku_calls = [c for c in runner.calls if c["route"] == "haiku"]
    assert len(haiku_calls) == 1
    assert haiku_calls[0]["t"] >= reset, (
        "a fresh pool must honour the pause persisted by the previous run"
    )


def test_run_stops_with_a_clear_status_when_no_route_can_run_queued_jobs(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    clock = FakeClock()
    routes = make_routes(tmp_path, tools_off="false", sandbox='""')
    pool_cfg = make_pool_config(tmp_path, worker_routes=("haiku",))
    store = make_store(tmp_path)
    key = store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                        prompt="@OK@ synthetic job", inputs={"n": 1})
    from compendium.pipeline.pool import Pool, load_pool_config
    from compendium.pipeline.runner import Runner
    from compendium.routes import load_routes

    pool = Pool(load_routes(routes), load_pool_config(pool_cfg),
                FakeRouteRunner(clock), clock, store=store)
    runner = Runner(store, pool, clock, "s1", status_path=None)
    outcome = {}
    thread = threading.Thread(target=lambda: outcome.update(runner.run()), daemon=True)
    thread.start()
    thread.join(timeout=10)
    assert not thread.is_alive(), (
        "the runner polled forever with no route able to run any queued job"
    )
    assert outcome["blocked"]
    assert "no eligible route" in outcome["blocked"]
    assert store.state(key) == "queued"
    gate = json.loads((tmp_path / "data" / "gates" / "s1.json").read_text())
    assert gate["status"] == "FAIL"


class RacingPool(Pool):
    """Dispatch-race stand-in: a worker thread takes the last slot between the
    eligible() check and reserve_slot(), holds it until the clock passes
    release_at, then gives it back. The reserve must fail the dispatch."""

    def __init__(self, *args, release_at=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.race_rounds = 1
        self.release_at = release_at
        self.racer_error = None

    def reserve_slot(self, name, timeout=0.0):
        if self.race_rounds > 0:
            self.race_rounds -= 1

            def grab():
                try:
                    self.states[name].take_slot()
                    while self.clock.now() < self.release_at:
                        self.clock.sleep(5.0)
                    self.states[name].give_slot()
                except BaseException as exc:  # noqa: BLE001 - test race observer
                    self.racer_error = exc

            threading.Thread(target=grab, daemon=True).start()
            return False
        return super().reserve_slot(name, timeout)


def test_slot_race_never_runs_a_job_past_the_route_cap(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    clock = FakeClock()
    store = make_store(tmp_path)
    for n in range(2):
        store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                      prompt=f"@OK@ synthetic job {n}", inputs={"n": n})
    from compendium.pipeline.pool import load_pool_config
    from compendium.pipeline.runner import Runner
    from compendium.routes import load_routes

    routes_path = make_routes(tmp_path, worker_names=("haiku",))
    pool_cfg = load_pool_config(make_pool_config(
        tmp_path, worker_routes=("haiku",), max_concurrency=1
    ))
    route_runner = FakeRouteRunner(clock)
    release_at = clock.now() + 50.0
    pool = RacingPool(load_routes(routes_path), pool_cfg, route_runner, clock,
                      store=store, release_at=release_at)
    Runner(store, pool, clock, "s1", status_path=None).run()
    assert pool.racer_error is None, pool.racer_error
    assert store.counts("s1")["done"] == 2
    calls = [c for c in route_runner.calls if c["route"] == "haiku"]
    assert len(calls) == 2
    assert all(c["t"] >= release_at for c in calls), (
        "a job ran while the racing thread held the only slot"
    )


def test_status_note_is_written_while_every_route_is_paused(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    clock = FakeClock()
    store = make_store(tmp_path)
    store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                  prompt="@OK@ synthetic job", inputs={"n": 1})
    from compendium.pipeline import runner as runner_module
    from compendium.pipeline.pool import load_pool_config
    from compendium.pipeline.runner import Runner
    from compendium.routes import load_routes

    routes_path = make_routes(tmp_path, worker_names=("haiku",))
    pool_cfg = load_pool_config(make_pool_config(tmp_path, worker_routes=("haiku",)))
    pool = Pool(load_routes(routes_path), pool_cfg, FakeRouteRunner(clock), clock,
                store=store)
    reset = clock.now() + 1200.0
    pool.note_quota("haiku", reset)
    status_path = tmp_path / "status.md"
    original_status_text = runner_module.status_text
    write_times = []

    def spy_status_text(store_arg):
        write_times.append(clock.now())
        return original_status_text(store_arg)

    monkeypatch.setattr(runner_module, "status_text", spy_status_text)
    Runner(store, pool, clock, "s1", status_path=status_path,
           status_interval_s=300.0).run()
    assert store.counts("s1")["done"] == 1
    assert write_times, "no status note was written at all"
    assert any(t < reset for t in write_times), (
        f"no status write during the pause (reset at {reset}): {write_times}"
    )


def test_cli_blocked_run_exits_nonzero_and_writes_a_fail_gate(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    clock = FakeClock()
    routes = make_routes(tmp_path, tools_off="false", sandbox='""')
    pool_cfg = make_pool_config(tmp_path, worker_routes=("haiku",))
    store = make_store(tmp_path)
    store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                  prompt="@OK@ synthetic job", inputs={"n": 1})
    from compendium.pipeline.cli import main

    exit_code = main(
        ["run", "--stage", "s1", "--routes", str(routes),
         "--pool-config", str(pool_cfg)],
        clock=clock,
        route_runner=FakeRouteRunner(clock),
    )
    assert exit_code != 0
    err = capsys.readouterr().err
    assert "no eligible route" in err
    gate = json.loads((tmp_path / "data" / "gates" / "s1.json").read_text())
    assert gate["status"] == "FAIL"
    assert store.state(job_key("synth", "v1", {"n": 1})) == "queued"


def test_stop_flag_drains_running_jobs_and_a_later_run_resumes(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    clock = FakeClock()
    routes = make_routes(tmp_path, worker_names=("haiku",))
    pool_cfg = make_pool_config(tmp_path, worker_routes=("haiku",), max_concurrency=1)
    store = make_store(tmp_path)
    first = store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                          prompt="@OK@ running synthetic job", inputs={"n": 1})
    second = store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                           prompt="@OK@ queued synthetic job", inputs={"n": 2})
    from compendium.pipeline.cli import main

    argv = ["run", "--stage", "s1", "--routes", str(routes),
            "--pool-config", str(pool_cfg)]
    release = threading.Event()
    runner_a = BlockingRouteRunner(clock, release)
    thread_a = threading.Thread(target=main, args=(argv, clock, runner_a), daemon=True)
    thread_a.start()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if store.state(first) == "running":
            break
        time.sleep(0.02)
    assert store.state(first) == "running"

    assert main(["run", "--stop"]) == 0
    release.set()
    thread_a.join(timeout=30)
    assert not thread_a.is_alive()
    assert store.state(first) == "done"
    assert store.state(second) == "queued"
    assert len(runner_a.calls) == 1, "a new job started after the stop flag"

    assert main(argv, clock=clock, route_runner=FakeRouteRunner(clock)) == 0
    assert store.counts("s1")["done"] == 2
    assert not (tmp_path / "data" / "pipeline" / "_stop").exists()


class SemanticHaikuRunner(FakeRouteRunner):
    """The haiku route returns a schema-valid reply that fails the semantic
    check; every other route replies validly."""

    def run(self, cmd, cwd, env=None, timeout=None, stdin_text=None):
        route = "opus" if "--opus" in cmd else ("glm" if "--glm" in cmd else "haiku")
        if route == "haiku" and "@SEMANTIC@" in (stdin_text or ""):
            self.calls.append({"route": route, "t": self.clock.now(),
                               "prompt": stdin_text})
            self.clock.sleep(1.0)
            return RunResult(returncode=0, stdout=pipeline_fake_route.SEMANTIC)
        return super().run(cmd, cwd, env, timeout, stdin_text)


def test_semantic_failure_after_schema_pass_goes_to_the_retry_path(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    store = make_store(tmp_path)
    key = store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                        prompt="@SEMANTIC@ synthetic job", inputs={"n": 1})
    runner = SemanticHaikuRunner(FakeClock(), bad_routes=())
    assert run_pipeline(store, tmp_path, ("haiku", "glm"), runner) == 0
    assert store.counts("s1")["done"] == 1
    assert store.attempts(key) == 1
    assert "prompt_chars must be positive" in (store.errors(key) or "")
    assert store.job_route(key) == "glm"
    routes_tried = [c["route"] for c in runner.calls]
    assert routes_tried == ["haiku", "glm"]


def test_pool_defaults_to_16_workers(tmp_path):
    from compendium.pipeline.cli import DEFAULT_POOL_CONFIG
    from compendium.pipeline.pool import DEFAULT_WORKERS, load_pool_config

    assert DEFAULT_WORKERS == 16
    assert load_pool_config(DEFAULT_POOL_CONFIG).workers == 16
    bare = make_pool_config(tmp_path, worker_routes=("haiku",), workers=None)
    assert "[pool]" not in bare.read_text()
    assert load_pool_config(bare).workers == DEFAULT_WORKERS


class StopFlagWritingRunner(FakeRouteRunner):
    """Writes the runner's stop flag on its first route call, so the run is
    draining while the escalation waits out a long quota pause."""

    def __init__(self, clock, stop_path, **kwargs):
        super().__init__(clock, **kwargs)
        self.stop_path = stop_path

    def run(self, cmd, cwd, env=None, timeout=None, stdin_text=None):
        self.stop_path.write_text("")
        return super().run(cmd, cwd, env, timeout, stdin_text)


def test_drain_keeps_the_run_lease_alive_past_1800s(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    clock = FakeClock()
    store = make_store(tmp_path)
    key = store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                        prompt="@INVALID@ @OPUS_ACCEPT@ synthetic job",
                        inputs={"n": 1})
    from compendium.pipeline.pool import load_pool_config
    from compendium.pipeline.queue import LEASE_S
    from compendium.pipeline.runner import Runner
    from compendium.routes import load_routes

    routes_path = make_routes(tmp_path, worker_names=("haiku",))
    pool_cfg = load_pool_config(make_pool_config(tmp_path, worker_routes=("haiku",)))
    stop_path = tmp_path / "stop"
    route_runner = StopFlagWritingRunner(clock, stop_path, bad_routes=("haiku",))
    pool = Pool(load_routes(routes_path), pool_cfg, route_runner, clock, store=store)
    reset = clock.now() + 2500.0
    pool.note_quota("opus", reset)
    start = clock.now()
    heartbeats = []
    original_heartbeat = store.heartbeat_run

    def spy_heartbeat(run_id):
        heartbeats.append(clock.now())
        original_heartbeat(run_id)

    store.heartbeat_run = spy_heartbeat
    Runner(store, pool, clock, "s1", status_path=None, stop_path=stop_path).run()
    assert store.state(key) == "done"
    assert max(heartbeats) >= start + LEASE_S, (
        f"the lease was not heartbeated during the drain "
        f"(max {max(heartbeats)}, lease needs {start + LEASE_S})"
    )


def make_file_route(tmp_path):
    block = (
        ROUTE_ENTRY.replace("NAME", "haiku")
        .replace("ARGV", json.dumps(route_argv("haiku")))
        .replace("TOOLS", "true")
        .replace("SANDBOX", '""')
        .replace(
            "stdin_prompt = true",
            'stdin_prompt = false\nprompt_file_flag = "--file"',
        )
    )
    path = tmp_path / "routes-file.toml"
    path.write_text(block)
    return path


class FileRecordingRunner:
    """Route boundary for a route that takes the prompt as an attached file:
    reads the file after the flag and reports its length."""

    def __init__(self, clock, flag="--file"):
        self.clock = clock
        self.flag = flag
        self.calls = []

    def run(self, cmd, cwd, env=None, timeout=None, stdin_text=None):
        self.calls.append({"cmd": list(cmd), "stdin": stdin_text})
        path = cmd[cmd.index(self.flag) + 1]
        content = Path(path).read_text()
        self.clock.sleep(1.0)
        return RunResult(
            returncode=0,
            stdout=json.dumps({"answer": "ok", "prompt_chars": len(content)}),
        )


def test_attached_file_prompt_reaches_the_route_through_the_file_flag(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    clock = FakeClock()
    store = make_store(tmp_path)
    prompt = "@OK@ attached-file synthetic job"
    key = store.enqueue(stage="s1", job_type="synth", prompt_version="v1",
                        prompt=prompt, inputs={"n": 1})
    from compendium.pipeline.cli import main

    routes = make_file_route(tmp_path)
    pool_cfg = make_pool_config(tmp_path, worker_routes=("haiku",))
    route_runner = FileRecordingRunner(clock)
    exit_code = main(
        ["run", "--stage", "s1", "--routes", str(routes),
         "--pool-config", str(pool_cfg)],
        clock=clock,
        route_runner=route_runner,
    )
    assert exit_code == 0
    assert store.counts("s1")["done"] == 1
    output = json.loads(store.output(key))
    assert output["prompt_chars"] == len(prompt)
    record = route_runner.calls[0]
    assert record["stdin"] is None
    assert record["cmd"][-2:] == ["--file", record["cmd"][-1]]
    assert record["cmd"][-1].endswith(".prompt")
    assert prompt not in record["cmd"], "the prompt text leaked into argv"


def test_opencode_route_declares_the_prompt_file_flag():
    from compendium.routes import load_routes

    repo_config = Path(__file__).resolve().parents[1] / "config" / "routes.toml"
    assert load_routes(repo_config)["opencode"].prompt_file_flag == "--file"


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
