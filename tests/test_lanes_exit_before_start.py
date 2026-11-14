"""A lane that exits rc 0 while its note is still todo never started the Task: relaunch it, capped, then hard block."""

from compendium.lanes import RunResult, parse_task_note
from conftest import write_task
from fakes import FakeClock, FakeRunner, make_driver
from test_lanes_driver import make_lanes

RC0 = RunResult()


def driver_for(vault, path_results, **overrides):
    tmp_path, tasks, lanes_root = vault
    make_lanes(tmp_path, 5)
    runner = FakeRunner(results=path_results)
    overrides.setdefault("builder_alive", lambda task: False)
    return make_driver(tmp_path, tasks, lanes_root, runner, FakeClock(), **overrides), runner


def run_ticks(driver, n):
    for _ in range(n):
        driver.tick()
        driver.drain()


def test_todo_exit_with_no_builder_is_relaunched_and_counted(vault):
    _, tasks, _ = vault
    path = write_task(tasks, "C-03", tier=2)
    driver, runner = driver_for(vault, [RC0, RC0])
    run_ticks(driver, 2)
    assert len(runner.calls) == 2
    assert runner.calls[1][0][-1] == "/forge next ai-agents-compendium C-03"
    note = path.read_text()
    assert "status: todo" in note
    assert "lane_relaunches: 2" in note
    assert "C-03" not in "\n".join(driver.stalled.values())


def test_third_todo_exit_hard_blocks_with_escalation(vault):
    tmp_path, tasks, _ = vault
    path = write_task(tasks, "C-03", tier=2)
    driver, runner = driver_for(vault, [RC0, RC0, RC0])
    run_ticks(driver, 4)
    assert len(runner.calls) == 3
    note = path.read_text()
    assert "status: blocked" in note
    assert 'blocked_reason: "HARD: lane keeps exiting before the Task starts"' in note
    assert "needs_user: true" in note
    assert "lane_relaunches: 2" in note
    record = (tmp_path / "escalations" / "C-03.md").read_text()
    assert "lane keeps exiting before the Task starts" in record
    assert "hard: true" in record
    assert "Opus decision already used" not in record


def test_mid_task_hard_block_record_does_not_claim_an_opus_decision_was_used(vault):
    tmp_path, tasks, _ = vault
    path = write_task(tasks, "C-01", tier=2, status="doing", relaunches=2)
    driver, _ = driver_for(vault, [RC0])
    run_ticks(driver, 1)
    assert "status: blocked" in path.read_text()
    record = (tmp_path / "escalations" / "C-01.md").read_text()
    assert "lane keeps exiting mid-Task" in record
    assert "Opus decision already used" not in record


def test_todo_exit_with_builder_alive_keeps_the_stalled_line_and_no_count(vault):
    _, tasks, _ = vault
    path = write_task(tasks, "C-07", tier=2)
    driver, runner = driver_for(vault, [RC0, RC0], builder_alive=lambda task: True)
    run_ticks(driver, 2)
    assert len(runner.calls) == 1
    assert "lane_relaunches" not in path.read_text()
    assert "C-07: exited without status change" in "\n".join(driver.snapshot_lines())


def test_needs_user_todo_note_is_not_relaunched(vault):
    _, tasks, _ = vault
    path = write_task(tasks, "C-07", tier=2)

    def set_needs_user():
        path.write_text(path.read_text().replace("tier: 2", "tier: 2\nneeds_user: true"))

    tmp_path, _, lanes_root = vault
    make_lanes(tmp_path, 5)
    runner = FakeRunner(results=[RC0], gate=set_needs_user)
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock(), builder_alive=lambda t: False)
    run_ticks(driver, 2)
    assert len(runner.calls) == 1
    assert "lane_relaunches" not in path.read_text()


def test_count_survives_a_driver_restart(vault):
    _, tasks, _ = vault
    path = write_task(tasks, "C-03", tier=2, relaunches=2)
    driver, runner = driver_for(vault, [RC0])
    run_ticks(driver, 1)
    assert parse_task_note(path).status == "blocked"
    assert len(runner.calls) == 1
