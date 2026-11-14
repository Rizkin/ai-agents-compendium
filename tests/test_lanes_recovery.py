import threading

import pytest

from compendium.lanes import RunResult, parse_task_note
from conftest import write_task
from fakes import FakeClock, FakeRunner, make_driver
from test_lanes_driver import make_lanes

RC0 = RunResult()


def flip_to_done(path):
    def hook():
        path.write_text(path.read_text().replace("status: doing", "status: done"))

    return hook


def test_fresh_driver_requeues_stranded_doing_relaunch_once(vault):
    tmp_path, tasks, lanes_root = vault
    path = write_task(tasks, "C-01", tier=2, status="doing", relaunches=1)
    make_lanes(tmp_path, 5)
    runner = FakeRunner(results=[RC0], gate=flip_to_done(path))
    driver = make_driver(
        tmp_path, tasks, lanes_root, runner, FakeClock(), builder_alive=lambda task: False
    )
    driver.tick()
    assert len(runner.calls) == 1
    assert runner.calls[0][0][-1] == "/forge next ai-agents-compendium C-01"
    driver.drain()
    driver.tick()
    driver.drain()
    assert len(runner.calls) == 1
    note = path.read_text()
    assert "status: done" in note
    assert "lane_relaunches: 1" in note


@pytest.mark.parametrize("relaunches", [1, 2])
def test_recovery_does_not_hard_block_at_cap(vault, relaunches):
    tmp_path, tasks, lanes_root = vault
    path = write_task(tasks, "C-01", tier=2, status="doing", relaunches=relaunches)
    make_lanes(tmp_path, 5)
    runner = FakeRunner()
    driver = make_driver(
        tmp_path, tasks, lanes_root, runner, FakeClock(), builder_alive=lambda task: False
    )
    driver.tick()
    assert len(runner.calls) == 1
    note = path.read_text()
    assert "status: doing" in note
    assert "needs_user" not in note
    assert f"lane_relaunches: {relaunches}" in note


def test_stranded_needs_user_not_recovered(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-01", tier=2, status="doing", relaunches=1, needs_user=True)
    make_lanes(tmp_path, 5)
    runner = FakeRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    assert runner.calls == []


def test_stranded_with_live_builder_not_recovered(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-01", tier=2, status="doing", relaunches=1)
    make_lanes(tmp_path, 5)
    runner = FakeRunner()
    driver = make_driver(
        tmp_path, tasks, lanes_root, runner, FakeClock(), builder_alive=lambda task: True
    )
    driver.tick()
    assert runner.calls == []


def test_recovery_does_not_duplicate_while_tier_capped(vault):
    tmp_path, tasks, lanes_root = vault
    release = threading.Event()
    for i in (1, 2):
        write_task(tasks, f"C-{i:02d}", tier=2)
    make_lanes(tmp_path, 5)
    runner = FakeRunner(gate=lambda: release.wait(5))
    driver = make_driver(
        tmp_path, tasks, lanes_root, runner, FakeClock(), builder_alive=lambda task: False
    )
    driver.tick()
    write_task(tasks, "C-03", tier=2, status="doing", relaunches=1)
    driver.tick()
    driver.tick()
    assert len(driver.pending_relaunches) == 1
    assert driver.pending_relaunches[0].id == "C-03"
    release.set()
    driver.drain()


def test_in_lane_stranded_not_requeued_on_next_tick(vault):
    tmp_path, tasks, lanes_root = vault
    release = threading.Event()
    write_task(tasks, "C-01", tier=2, status="doing", relaunches=1)
    make_lanes(tmp_path, 5)
    runner = FakeRunner(gate=lambda: release.wait(5))
    driver = make_driver(
        tmp_path, tasks, lanes_root, runner, FakeClock(), builder_alive=lambda task: False
    )
    driver.tick()
    driver.tick()
    assert len(runner.calls) == 1
    release.set()
    driver.drain()


@pytest.mark.parametrize("status", ["done", "blocked", "todo"])
def test_queued_relaunch_dropped_when_note_not_doing(vault, status):
    tmp_path, tasks, lanes_root = vault
    path = write_task(tasks, "C-01", tier=2, status=status, blocked_by=["C-99"])
    make_lanes(tmp_path, 5)
    runner = FakeRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.pending_relaunches.append(parse_task_note(path))
    driver.tick()
    assert runner.calls == []
    assert driver.pending_relaunches == []


def test_queued_relaunch_dropped_when_needs_user(vault):
    tmp_path, tasks, lanes_root = vault
    path = write_task(tasks, "C-01", tier=2, status="doing", needs_user=True)
    make_lanes(tmp_path, 5)
    runner = FakeRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.pending_relaunches.append(parse_task_note(path))
    driver.tick()
    assert runner.calls == []
    assert driver.pending_relaunches == []


def test_ready_loop_skips_task_already_relaunched_this_tick(vault, monkeypatch):
    import compendium.lanes as lanes_mod

    tmp_path, tasks, lanes_root = vault
    path = write_task(tasks, "C-01", tier=2, status="doing", relaunches=1)
    make_lanes(tmp_path, 5)
    runner = FakeRunner()
    driver = make_driver(
        tmp_path, tasks, lanes_root, runner, FakeClock(), builder_alive=lambda t: False
    )
    queued = parse_task_note(path)
    driver.pending_relaunches.append(queued)
    monkeypatch.setattr(lanes_mod, "ready_tasks", lambda tasks_dir: [queued])
    driver.tick()
    driver.drain()
    assert len(runner.calls) == 1
    assert driver.pending_relaunches == []
