import threading

from conftest import write_task
from fakes import FakeClock, FakeRunner, make_driver


def make_lanes(vault, count):
    lanes_root = vault / "lanes-root"
    for n in range(1, count + 1):
        (lanes_root / f"ai-agents-compendium-lane{n}").mkdir(exist_ok=True)
    return lanes_root


def test_launch_command_shape_and_lane_assignment(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-05", tier=3)
    make_lanes(tmp_path, 5)
    runner = FakeRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    cmd, cwd, env, timeout = runner.calls[0]
    assert cmd[:6] == [
        "claude",
        "-p",
        "--model",
        "haiku",
        "--permission-mode",
        "auto",
    ]
    assert cmd[6] == "--append-system-prompt"
    assert "Never use run_in_background" in cmd[7]
    assert cmd[-1] == "/forge next ai-agents-compendium C-05"
    assert cwd == str(lanes_root / "ai-agents-compendium-lane1")
    assert timeout == 7200
    assert env["PATH"].startswith("/opt/nvm/bin:")


def test_launch_does_not_write_task_note(vault):
    tmp_path, tasks, lanes_root = vault
    path = write_task(tasks, "C-07", tier=2)
    make_lanes(tmp_path, 5)
    release = threading.Event()
    runner = FakeRunner(gate=lambda: release.wait(5))
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    before = path.read_bytes()
    driver.tick()
    assert path.read_bytes() == before
    release.set()
    driver.drain()


def test_rc0_exit_with_todo_note_and_live_builder_launched_once_with_status_line(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-07", tier=2)
    make_lanes(tmp_path, 5)
    clock = FakeClock()
    runner = FakeRunner()
    driver = make_driver(
        tmp_path, tasks, lanes_root, runner, clock, builder_alive=lambda task: True
    )
    driver.tick()
    driver.drain()
    driver.tick()
    clock.t += 301
    driver.tick()
    driver.drain()
    assert len(runner.calls) == 1
    content = (tmp_path / "lanes" / "_status.md").read_text()
    assert "C-07: exited without status change" in content


def test_new_driver_run_relaunches_todo_note_after_rc0_exit(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-07", tier=2)
    make_lanes(tmp_path, 5)
    runner = FakeRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    restarted = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    restarted.tick()
    restarted.drain()
    assert len(runner.calls) == 2
    assert runner.calls[1][0][-1] == "/forge next ai-agents-compendium C-07"


def test_running_task_not_relaunched_on_next_tick(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-07", tier=2)
    make_lanes(tmp_path, 5)
    release = threading.Event()
    runner = FakeRunner(gate=lambda: release.wait(5))
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.tick()
    release.set()
    driver.drain()
    assert len(runner.calls) == 1


def test_tier2_cap_is_two(vault):
    tmp_path, tasks, lanes_root = vault
    for i in range(1, 5):
        write_task(tasks, f"C-{i:02d}", tier=2)
    make_lanes(tmp_path, 5)
    runner = FakeRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    assert len(runner.calls) == 2


def test_five_lanes_with_mixed_tiers(vault):
    tmp_path, tasks, lanes_root = vault
    for i in range(1, 5):
        write_task(tasks, f"T2-{i}", tier=2)
    for i in range(1, 5):
        write_task(tasks, f"T3-{i}", tier=3)
    make_lanes(tmp_path, 5)
    runner = FakeRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    tier_of = {call[0][-1].split()[-1]: call for call in runner.calls}
    assert len(runner.calls) == 5
    assert len([k for k in tier_of if k.startswith("T2-")]) == 2
    assert len([k for k in tier_of if k.startswith("T3-")]) == 3


def test_tier_outside_2_and_3_is_refused(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-09", tier=1)
    make_lanes(tmp_path, 5)
    runner = FakeRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    assert runner.calls == []
    assert list(driver.refusals.values()) == [
        "C-09: tier 1 refused (builders run at tier 2 or 3 only)"
    ]


def test_refusals_dedupe_per_task_across_ticks(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-09", tier=1)
    make_lanes(tmp_path, 5)
    clock = FakeClock()
    driver = make_driver(tmp_path, tasks, lanes_root, FakeRunner(), clock)
    for _ in range(3):
        driver.tick()
        clock.t += 301
    assert len(driver.refusals) == 1
    content = (tmp_path / "lanes" / "_status.md").read_text()
    assert content.count("refused: C-09") == 1
