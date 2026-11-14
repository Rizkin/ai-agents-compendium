from datetime import datetime

from compendium.lanes import RunResult, parse_reset_time
from conftest import write_task
from fakes import FakeClock, FakeRunner, make_driver
from test_lanes_driver import make_lanes

T0 = datetime(2026, 11, 14, 8, 0).timestamp()
RESET = datetime(2026, 11, 14, 14, 30).timestamp()

LIMIT_RESULT = RunResult(returncode=1, stdout="usage limit reached; resets at 14:30")


def test_parse_reset_time_same_day():
    assert parse_reset_time("resets at 14:30", T0) == RESET


def test_parse_reset_time_rolls_to_tomorrow_when_past():
    after = datetime(2026, 11, 14, 15, 0).timestamp()
    tomorrow = datetime(2026, 11, 15, 14, 30).timestamp()
    assert parse_reset_time("resets at 14:30", after) == tomorrow


def test_parse_reset_time_missing_time_is_none():
    assert parse_reset_time("usage limit hit", T0) is None


def test_parse_reset_time_invalid_hour_is_none():
    assert parse_reset_time("resets at 24:00", T0) is None


def test_parse_reset_time_invalid_minute_is_none():
    assert parse_reset_time("resets at 14:99", T0) is None


def test_usage_limit_pauses_launches(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-01", tier=2)
    write_task(tasks, "C-02", tier=2)
    make_lanes(tmp_path, 5)
    runner = FakeRunner(results=[LIMIT_RESULT, RunResult()])
    clock = FakeClock(start=T0)
    driver = make_driver(tmp_path, tasks, lanes_root, runner, clock)
    driver.tick()
    driver.drain()
    assert driver.paused_until == RESET
    assert driver.usage_limit_hit
    assert len(runner.calls) == 2
    driver.tick()
    driver.drain()
    assert len(runner.calls) == 2


def test_after_reset_resumes_at_three_lanes(vault):
    tmp_path, tasks, lanes_root = vault
    for i in range(1, 9):
        write_task(tasks, f"C-{i:02d}", tier=3)
    make_lanes(tmp_path, 5)
    runner = FakeRunner(
        results=[LIMIT_RESULT, RunResult(), RunResult(), RunResult()]
        + [RunResult()] * 3
    )
    clock = FakeClock(start=T0)
    driver = make_driver(tmp_path, tasks, lanes_root, runner, clock)
    driver.tick()
    driver.drain()
    clock.t = RESET + 10
    driver.tick()
    driver.drain()
    assert len(runner.calls) == 4 + 3


def test_usage_limit_restores_note_to_todo_and_relaunches_after_reset(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-01", tier=2)
    make_lanes(tmp_path, 5)
    runner = FakeRunner(results=[LIMIT_RESULT, RunResult()])
    clock = FakeClock(start=T0)
    driver = make_driver(tmp_path, tasks, lanes_root, runner, clock)
    driver.tick()
    driver.drain()
    assert "status: todo" in (tasks / "C-01.md").read_text()
    clock.t = RESET + 10
    driver.tick()
    driver.drain()
    assert len(runner.calls) == 2
    assert runner.calls[1][0][-1] == "/forge next ai-agents-compendium C-01"
