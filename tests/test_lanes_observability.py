import os
import subprocess
from pathlib import Path

import pytest

from compendium import forge_obs
from compendium.forge_obs import ForgeObserver, NullObserver
from compendium.lanes import RunResult, main
from conftest import write_task
from fakes import FakeClock, FakeRunner, make_driver
from test_lanes_driver import make_lanes


class Recorder(NullObserver):
    enabled = True

    def __init__(self):
        self.events = []

    def driver_start(self):
        self.events.append(("driver_start",))

    def driver_end(self, reason):
        self.events.append(("driver_end", reason))

    def lane_start(self, lane, task):
        self.events.append(("lane_start", lane, task.id, task.tier))
        return f"h-{task.id}"

    def lane_end(self, handle, outcome):
        self.events.append(("lane_end", handle, outcome))

    def sync_waits(self, waiting):
        self.events.append(("waits", dict(waiting)))

    def escalation(self, task_id, exit_code, text, decision):
        self.events.append(
            ("escalation", task_id, exit_code, forge_obs.error_class(text), decision)
        )

    def quota(self, task_id):
        self.events.append(("quota", task_id))

    def reap(self):
        self.events.append(("reap",))

    def tick(self, now):
        self.events.append(("tick",))

    def running_block(self):
        return ["## Running now", "- model.call · p/T · 3 min"]

    def of(self, kind):
        return [e for e in self.events if e[0] == kind]


def driver_with(vault, runner, observer, **kw):
    tmp_path, tasks, lanes_root = vault
    return make_driver(tmp_path, tasks, lanes_root, runner, FakeClock(), observer=observer, **kw)


def test_lane_span_opens_at_launch_with_lane_task_and_tier_and_closes_relaunched(vault):
    tmp_path, tasks, _ = vault
    write_task(tasks, "C-05", tier=3)
    make_lanes(tmp_path, 5)
    rec = Recorder()
    driver = driver_with(vault, FakeRunner(), rec)
    driver.tick()
    driver.drain()
    assert rec.of("lane_start") == [("lane_start", 1, "C-05", 3)]
    assert rec.of("lane_end") == [("lane_end", "h-C-05", "relaunched")]


def test_lane_outcome_done_when_the_lane_finished_the_task(vault):
    tmp_path, tasks, _ = vault
    path = write_task(tasks, "C-05", tier=2)
    make_lanes(tmp_path, 5)
    rec = Recorder()
    driver = driver_with(
        vault,
        FakeRunner(
            gate=lambda: path.write_text(path.read_text().replace("status: todo", "status: done"))
        ),
        rec,
    )
    driver.tick()
    driver.drain()
    assert rec.of("lane_end") == [("lane_end", "h-C-05", "done")]


def test_lane_outcome_escalated_then_hard(vault):
    tmp_path, tasks, _ = vault
    write_task(tasks, "C-01", tier=2)
    make_lanes(tmp_path, 5)
    rec = Recorder()
    runner = FakeRunner(
        results=[
            RunResult(returncode=1, stderr="429 rate limit"),
            RunResult(stdout="DECISION: retry"),
        ]
    )
    driver = driver_with(vault, runner, rec)
    driver.tick()
    driver.drain()
    assert rec.of("lane_end") == [("lane_end", "h-C-01", "escalated")]


def test_lane_outcome_hard_when_it_fails_again_after_its_one_opus_decision(vault):
    tmp_path, tasks, _ = vault
    write_task(tasks, "C-02", tier=2, escalations=1)
    make_lanes(tmp_path, 5)
    rec = Recorder()
    driver = driver_with(vault, FakeRunner(results=[RunResult(returncode=1)]), rec)
    driver.tick()
    driver.drain()
    assert rec.of("lane_end") == [("lane_end", "h-C-02", "hard")]


def test_lane_outcome_when_the_lane_set_needs_user_is_hard(vault):
    tmp_path, tasks, _ = vault
    path = write_task(tasks, "C-01", tier=2)
    make_lanes(tmp_path, 5)
    rec = Recorder()
    driver = driver_with(
        vault,
        FakeRunner(
            gate=lambda: path.write_text(
                path.read_text().replace("status: todo", "status: blocked\nneeds_user: true")
            )
        ),
        rec,
    )
    driver.tick()
    driver.drain()
    assert rec.of("lane_end") == [("lane_end", "h-C-01", "hard")]


def test_usage_limit_closes_the_lane_as_infra_and_records_the_quota_hit(vault):
    tmp_path, tasks, _ = vault
    write_task(tasks, "C-01", tier=2)
    make_lanes(tmp_path, 5)
    rec = Recorder()
    runner = FakeRunner(
        results=[RunResult(returncode=1, stdout="usage limit reached; resets at 14:30")]
    )
    driver = driver_with(vault, runner, rec)
    driver.tick()
    driver.drain()
    assert rec.of("lane_end") == [("lane_end", "h-C-01", "infra")]
    assert rec.of("quota") == [("quota", "C-01")]


def test_reap_runs_at_driver_start_and_after_each_lane_ends(vault):
    tmp_path, tasks, _ = vault
    write_task(tasks, "C-01", tier=2)
    make_lanes(tmp_path, 5)
    rec = Recorder()
    driver = driver_with(vault, FakeRunner(), rec)
    driver.start_observing()
    assert rec.of("driver_start") == [("driver_start",)]
    assert len(rec.of("reap")) == 1
    driver.tick()
    driver.drain()
    assert len(rec.of("reap")) == 2


def test_waiting_tasks_get_a_reason_and_launched_tasks_leave_the_waits(vault):
    tmp_path, tasks, _ = vault
    write_task(tasks, "C-01", tier=2)
    write_task(tasks, "C-02", tier=2)
    write_task(tasks, "C-03", tier=2)
    write_task(tasks, "C-04", tier=3, blocked_by=("C-01",))
    write_task(tasks, "C-05", tier=3, needs_user=True, blocked_reason="HARD: x")
    make_lanes(tmp_path, 5)
    rec = Recorder()
    release = __import__("threading").Event()
    driver = driver_with(vault, FakeRunner(gate=lambda: release.wait(5)), rec)
    driver.tick()
    waits = rec.of("waits")[-1][1]
    assert waits == {"C-03": "slot", "C-04": "blocker", "C-05": "needs_user"}
    release.set()
    driver.drain()


def test_a_usage_limit_pause_is_the_wait_reason_while_paused(vault):
    tmp_path, tasks, _ = vault
    write_task(tasks, "C-01", tier=2)
    write_task(tasks, "C-02", tier=2)
    make_lanes(tmp_path, 5)
    rec = Recorder()
    runner = FakeRunner(
        results=[RunResult(returncode=1, stdout="usage limit reached; resets at 23:59")]
    )
    driver = driver_with(vault, runner, rec, tier_caps={2: 1, 3: 4})
    driver.tick()
    driver.drain()
    driver.tick()
    assert rec.of("waits")[-1][1].get("C-02") == "paused"


def test_a_stop_request_makes_the_waiting_tasks_paused(vault):
    tmp_path, tasks, _ = vault
    write_task(tasks, "C-01", tier=2)
    make_lanes(tmp_path, 5)
    rec = Recorder()
    driver = driver_with(vault, FakeRunner(), rec)
    driver.stop()
    driver.tick()
    assert rec.of("waits")[-1][1] == {"C-01": "paused"}


def test_each_opus_escalation_call_is_an_event_with_exit_code_class_and_decision_never_the_text(
    vault,
):
    tmp_path, tasks, _ = vault
    write_task(tasks, "C-01", tier=2)
    make_lanes(tmp_path, 5)
    rec = Recorder()
    runner = FakeRunner(
        results=[
            RunResult(returncode=1, stderr="boom"),
            RunResult(returncode=1, stderr="429 usage limit reached for key sk-abcdefghijklmnop"),
        ]
    )
    driver = driver_with(vault, runner, rec)
    driver.tick()
    driver.drain()
    assert rec.of("escalation") == [("escalation", "C-01", 1, "rate_limit", None)]


def test_a_successful_escalation_records_its_decision(vault):
    tmp_path, tasks, _ = vault
    write_task(tasks, "C-01", tier=2)
    make_lanes(tmp_path, 5)
    rec = Recorder()
    runner = FakeRunner(results=[RunResult(returncode=1), RunResult(stdout="DECISION: retry")])
    driver = driver_with(vault, runner, rec)
    driver.tick()
    driver.drain()
    assert rec.of("escalation") == [("escalation", "C-01", 0, "unknown", "retry")]


def test_the_observer_ticks_every_driver_tick(vault):
    tmp_path, _tasks, _ = vault
    make_lanes(tmp_path, 5)
    rec = Recorder()
    driver = driver_with(vault, FakeRunner(), rec)
    driver.tick()
    driver.tick()
    assert len(rec.of("tick")) == 2


def test_the_exit_writes_zero_lanes_busy_and_who_exited_and_why(vault):
    tmp_path, _tasks, _ = vault
    make_lanes(tmp_path, 5)
    rec = Recorder()
    driver = driver_with(vault, FakeRunner(), rec)
    driver.tick()
    driver.finish("drained")
    text = (tmp_path / "lanes" / "_status.md").read_text()
    lines = text.splitlines()
    assert lines[0] == "lanes busy: 0/5"
    assert any(line.startswith("driver: exited ") and line.endswith("(drained)") for line in lines)
    assert rec.of("driver_end") == [("driver_end", "drained")]


def test_the_status_note_carries_the_running_now_block(vault):
    tmp_path, _tasks, _ = vault
    make_lanes(tmp_path, 5)
    driver = driver_with(vault, FakeRunner(), Recorder())
    driver.tick()
    text = (tmp_path / "lanes" / "_status.md").read_text()
    assert "## Running now\n- model.call · p/T · 3 min" in text


def test_without_an_observer_nothing_changes(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-01", tier=2)
    make_lanes(tmp_path, 5)
    driver = make_driver(tmp_path, tasks, lanes_root, FakeRunner(), FakeClock())
    driver.tick()
    driver.drain()
    text = (tmp_path / "lanes" / "_status.md").read_text()
    assert "Running now" not in text
    assert "driver:" not in text


def test_an_observer_that_raises_never_stops_the_driver(vault):
    tmp_path, tasks, _ = vault
    write_task(tasks, "C-01", tier=2)
    make_lanes(tmp_path, 5)

    class Broken(Recorder):
        def lane_start(self, lane, task):
            raise RuntimeError("obs down")

        def sync_waits(self, waiting):
            raise RuntimeError("obs down")

        def tick(self, now):
            raise RuntimeError("obs down")

    runner = FakeRunner()
    driver = driver_with(vault, runner, Broken())
    driver.tick()
    driver.drain()
    assert len(runner.calls) >= 1


# ---- the Forge CLI observer


class CallLog:
    def __init__(self, ids=None):
        self.runs, self.spawns, self.ids = [], [], list(ids or [])

    def call(self, argv, env, timeout=10):
        self.runs.append((list(argv), dict(env)))
        if "span-start" in argv:
            return self.ids.pop(0) if self.ids else "0123456789abcdef"
        return ""

    def spawn(self, argv, env):
        self.spawns.append((list(argv), dict(env)))


def observer(log, forge_bin="/forge/bin", run="2026-11-15T09:00:00Z"):
    return ForgeObserver(
        Path(forge_bin), "ai-agents-compendium", run, call=log.call, spawn=log.spawn
    )


def attrs_of(argv):
    return dict(a.split("=", 1) for i, a in enumerate(argv) if i and argv[i - 1] == "--attr")


def test_the_driver_span_and_every_event_share_the_driver_run_and_the_lanes_task():
    log = CallLog(ids=["d" * 16])
    obs = observer(log)
    obs.driver_start()
    argv, env = log.runs[0]
    assert argv[:3] == ["/forge/bin/obs", "span-start", "driver"]
    assert argv[argv.index("--project") + 1] == "ai-agents-compendium"
    assert argv[argv.index("--task") + 1] == "_lanes"
    assert env["FORGE_TRACE_RUN"] == "2026-11-15T09:00:00Z"
    assert obs.driver_id == "d" * 16


def test_lane_span_is_a_child_of_the_driver_and_ends_with_its_outcome():
    log = CallLog(ids=["d" * 16, "1" * 16])
    obs = observer(log)
    obs.driver_start()
    from compendium.lanes import Task

    handle = obs.lane_start(2, Task("C-10", "todo", [], 3, None, Path("x")))
    argv, env = log.runs[-1]
    assert argv[1:3] == ["span-start", "lane"]
    assert attrs_of(argv) == {"lane": "2", "task_id": "C-10", "tier": "3"}
    assert env["FORGE_PARENT_SPAN"] == "d" * 16
    obs.lane_end(handle, "done")
    argv, _ = log.runs[-1]
    assert argv[1:3] == ["span-end", "1" * 16]
    assert argv[argv.index("--outcome") + 1] == "done"


def test_waits_open_close_and_change_reason_through_the_cli():
    log = CallLog(ids=["d" * 16, "a" * 16, "b" * 16, "c" * 16])
    obs = observer(log)
    obs.driver_start()
    obs.sync_waits({"C-03": "slot"})
    assert attrs_of(log.runs[-1][0]) == {"task_id": "C-03", "reason": "slot"}
    n = len(log.runs)
    obs.sync_waits({"C-03": "slot"})
    assert len(log.runs) == n
    obs.sync_waits({"C-03": "blocker"})
    assert [a[0][1] for a in log.runs[n:]] == ["span-end", "span-start"]
    obs.sync_waits({})
    assert log.runs[-1][0][1:3] == ["span-end", "b" * 16] or log.runs[-1][0][1] == "span-end"


def test_escalation_point_carries_exit_code_class_and_decision_only():
    log = CallLog(ids=["d" * 16])
    obs = observer(log)
    obs.driver_start()
    obs.escalation("C-01", 1, "429 usage limit reached for key sk-abcdefghijklmnop", None)
    argv, _env = log.runs[-1]
    assert argv[1:3] == ["point", "escalation"]
    assert attrs_of(argv) == {"task_id": "C-01", "exit_code": "1", "error_class": "rate_limit"}
    assert "sk-abc" not in " ".join(argv)
    obs.escalation("C-01", 0, "", "retry")
    assert attrs_of(log.runs[-1][0]) == {
        "task_id": "C-01",
        "exit_code": "0",
        "error_class": "unknown",
        "decision": "retry",
    }


def test_driver_end_closes_the_span_and_records_the_exit_reason():
    log = CallLog(ids=["d" * 16])
    obs = observer(log)
    obs.driver_start()
    obs.driver_end("drained")
    names = [a[0][1:3] for a in log.runs]
    assert ["point", "driver.exit"] in names
    exit_call = next(a for a in log.runs if a[0][1:3] == ["point", "driver.exit"])
    assert attrs_of(exit_call[0]) == {"reason": "drained"}
    end = next(a for a in log.runs if a[0][1] == "span-end")
    assert end[0][2] == "d" * 16
    assert log.spawns and log.spawns[-1][0][1] == "ship"


def test_ship_runs_at_most_once_a_minute_and_reap_is_detached():
    log = CallLog()
    obs = observer(log)
    obs.tick(1000.0)
    obs.tick(1030.0)
    obs.tick(1061.0)
    assert [s[0][1] for s in log.spawns] == ["ship", "ship"]
    obs.reap()
    assert log.spawns[-1][0] == ["/forge/bin/reap", "--kill"]
    for _, env in log.spawns:
        assert "FORGE_RUN_ID" not in env


def test_running_block_comes_from_obs_status_md_and_fails_open():
    log = CallLog()
    log.call_out = "## Running now\n- a · p/t · 2 min\n"
    obs = ForgeObserver(
        Path("/forge/bin"),
        "p",
        "r",
        call=lambda argv, env, timeout=10: log.call_out,
        spawn=log.spawn,
    )
    assert obs.running_block() == ["## Running now", "- a · p/t · 2 min"]

    def boom(argv, env, timeout=10):
        raise OSError("gone")

    assert (
        ForgeObserver(Path("/forge/bin"), "p", "r", call=boom, spawn=log.spawn).running_block()
        == []
    )
    broken = ForgeObserver(Path("/forge/bin"), "p", "r", call=boom, spawn=log.spawn)
    broken.driver_start()
    broken.lane_end(None, "done")
    broken.sync_waits({"C-1": "slot"})
    broken.escalation("C-1", 1, "x", None)
    broken.driver_end("error")


def test_error_class_never_returns_text():
    assert forge_obs.error_class("HTTP 429 Too Many Requests") == "rate_limit"
    assert forge_obs.error_class("401 unauthorized") == "auth"
    assert forge_obs.error_class("insufficient balance") == "balance"
    assert forge_obs.error_class("timed out") == "timeout"
    assert forge_obs.error_class("something else entirely") == "unknown"


def test_from_forge_is_a_null_observer_when_the_forge_cli_is_missing(tmp_path):
    assert isinstance(forge_obs.from_forge(tmp_path / "nope", "p", "r"), NullObserver)
    (tmp_path / "obs").write_text("#!/bin/sh\n")
    assert isinstance(forge_obs.from_forge(tmp_path, "p", "r"), ForgeObserver)


def test_main_start_passes_the_observer_and_finishes_with_drained(vault, monkeypatch):
    tmp_path, tasks, lanes_root = vault
    make_lanes(tmp_path, 5)
    rec = Recorder()
    monkeypatch.setattr("compendium.lanes.make_observer", lambda forge_bin, run: rec)
    monkeypatch.setattr("compendium.lanes.SubprocessRunner", lambda: FakeRunner())
    monkeypatch.setattr("compendium.lanes.acquire_start_lock", lambda vault, root: None)
    monkeypatch.setattr(
        "compendium.lanes.LaneDriver.tick", lambda self: setattr(self, "stopped", True)
    )
    monkeypatch.setattr("compendium.lanes.RealClock", FakeClock)
    rc = main(
        [
            "start",
            "--vault",
            str(tmp_path),
            "--tasks-dir",
            str(tasks),
            "--lanes-root",
            str(lanes_root),
        ]
    )
    assert rc == 0
    assert rec.of("driver_start") and rec.of("driver_end") == [("driver_end", "drained")]
    assert "driver: exited" in (tmp_path / "lanes" / "_status.md").read_text()


def test_main_start_reports_error_when_the_loop_raises(vault, monkeypatch):
    tmp_path, tasks, lanes_root = vault
    make_lanes(tmp_path, 5)
    rec = Recorder()
    monkeypatch.setattr("compendium.lanes.make_observer", lambda forge_bin, run: rec)
    monkeypatch.setattr("compendium.lanes.acquire_start_lock", lambda vault, root: None)

    def boom(self):
        raise RuntimeError("tick exploded")

    monkeypatch.setattr("compendium.lanes.LaneDriver.tick", boom)
    with pytest.raises(RuntimeError):
        main(
            [
                "start",
                "--vault",
                str(tmp_path),
                "--tasks-dir",
                str(tasks),
                "--lanes-root",
                str(lanes_root),
            ]
        )
    assert rec.of("driver_end") == [("driver_end", "error")]
    assert "(error)" in (tmp_path / "lanes" / "_status.md").read_text()


# ---- the real Forge CLI, when this machine has it

FORGE_BIN = Path(os.environ.get("FORGE_OBS_BIN", Path.home() / ".claude/skills/forge/bin"))


@pytest.mark.skipif(not (FORGE_BIN / "obs").exists(), reason="Forge bin/obs not installed here")
def test_against_the_real_forge_cli_the_driver_trace_lands_in_the_spool(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_STATE_DIR", str(tmp_path / "state"))
    obs = forge_obs.from_forge(FORGE_BIN, "ai-agents-compendium", "2026-11-15T09:00:00Z")
    assert isinstance(obs, ForgeObserver)
    obs.driver_start()
    assert len(obs.driver_id) == 16
    obs.driver_end("drained")
    spool = tmp_path / "state" / "events" / "ai-agents-compendium" / "_lanes.jsonl"
    names = [__import__("json").loads(line)["name"] for line in spool.read_text().splitlines()]
    assert "driver" in names and "driver.exit" in names
    status = subprocess.run(
        [str(FORGE_BIN / "obs"), "status", "--md"],
        check=False,
        capture_output=True,
        text=True,
        env=dict(os.environ, FORGE_STATE_DIR=str(tmp_path / "state")),
    )
    assert status.stdout.startswith("## Running now")
