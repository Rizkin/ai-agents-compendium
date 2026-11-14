import pytest

from compendium.lanes import RunResult, lane_command, parse_task_note
from conftest import write_task
from fakes import FakeClock, FakeRunner, make_driver
from test_lanes_driver import make_lanes

RC0 = RunResult()


def flip_to_doing(path):
    def hook():
        path.write_text(path.read_text().replace("status: todo", "status: doing"))

    return hook


def flip_to_doing_and_needs_user(path):
    def hook():
        path.write_text(
            path.read_text().replace(
                "status: todo", "status: doing\nneeds_user: true"
            )
        )

    return hook


def test_lane_env_has_bash_timeouts_and_escalation_env_does_not(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-01", tier=2)
    make_lanes(tmp_path, 5)
    runner = FakeRunner(
        results=[RunResult(returncode=1), RunResult(stdout="DECISION: retry")]
    )
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    lane_env = runner.calls[0][2]
    assert lane_env["BASH_DEFAULT_TIMEOUT_MS"] == "3600000"
    assert lane_env["BASH_MAX_TIMEOUT_MS"] == "3600000"
    opus_env = next(c for c in runner.calls if c[0][3] == "opus")[2]
    assert "BASH_DEFAULT_TIMEOUT_MS" not in opus_env
    assert "BASH_MAX_TIMEOUT_MS" not in opus_env


def test_lane_command_keeps_argv_and_adds_headless_system_prompt():
    assert lane_command("C-01") == [
        "claude",
        "-p",
        "--model",
        "haiku",
        "--permission-mode",
        "auto",
        "--append-system-prompt",
        (
            "You are a headless lane. Never use run_in_background. "
            "Run bin/build and every long command in the foreground. "
            "Do not end your turn until the Task is merged or blocked."
        ),
        "/forge next ai-agents-compendium C-01",
    ]


@pytest.mark.parametrize("blank_line", [False, True])
def test_rc0_doing_with_no_builder_relaunches(vault, blank_line):
    tmp_path, tasks, lanes_root = vault
    path = write_task(tasks, "C-01", tier=2, blank_line=blank_line)
    make_lanes(tmp_path, 5)
    runner = FakeRunner(results=[RC0, RC0], gate=flip_to_doing(path))
    driver = make_driver(
        tmp_path, tasks, lanes_root, runner, FakeClock(), builder_alive=lambda task: False
    )
    driver.tick()
    driver.drain()
    driver.tick()
    driver.drain()
    assert len(runner.calls) == 2
    assert runner.calls[1][0][-1] == "/forge next ai-agents-compendium C-01"
    assert "lane_relaunches: 2" in path.read_text()


def test_builder_alive_means_no_relaunch(vault):
    tmp_path, tasks, lanes_root = vault
    path = write_task(tasks, "C-01", tier=2)
    make_lanes(tmp_path, 5)
    runner = FakeRunner(results=[RC0], gate=flip_to_doing(path))
    driver = make_driver(
        tmp_path, tasks, lanes_root, runner, FakeClock(), builder_alive=lambda task: True
    )
    driver.tick()
    driver.drain()
    driver.tick()
    driver.drain()
    assert len(runner.calls) == 1
    assert "lane_relaunches" not in path.read_text()


def test_cap_two_then_hard_block_with_needs_user_and_escalation(vault):
    tmp_path, tasks, lanes_root = vault
    path = write_task(tasks, "C-01", tier=2)
    make_lanes(tmp_path, 5)
    runner = FakeRunner(results=[RC0, RC0, RC0], gate=flip_to_doing(path))
    driver = make_driver(
        tmp_path, tasks, lanes_root, runner, FakeClock(), builder_alive=lambda task: False
    )
    for _ in range(3):
        driver.tick()
        driver.drain()
    assert len(runner.calls) == 3
    note = path.read_text()
    assert "status: blocked" in note
    assert 'blocked_reason: "HARD: lane keeps exiting mid-Task"' in note
    assert "needs_user: true" in note
    assert "lane_relaunches: 2" in note
    escalation = (tmp_path / "escalations" / "C-01.md").read_text()
    assert "lane keeps exiting mid-Task" in escalation
    assert "hard: true" in escalation


def test_count_persisted_before_relaunch(vault):
    tmp_path, tasks, lanes_root = vault
    path = write_task(tasks, "C-01", tier=2)
    make_lanes(tmp_path, 5)
    snapshots = []

    def gate():
        flip_to_doing(path)()
        snapshots.append(path.read_text())

    runner = FakeRunner(results=[RC0, RC0], gate=gate)
    driver = make_driver(
        tmp_path, tasks, lanes_root, runner, FakeClock(), builder_alive=lambda task: False
    )
    driver.tick()
    driver.drain()
    driver.tick()
    driver.drain()
    assert "lane_relaunches" not in snapshots[0]
    assert "lane_relaunches: 1" in snapshots[1]


def test_needs_user_task_not_relaunched(vault):
    tmp_path, tasks, lanes_root = vault
    path = write_task(tasks, "C-01", tier=2)
    make_lanes(tmp_path, 5)
    runner = FakeRunner(results=[RC0], gate=flip_to_doing_and_needs_user(path))
    driver = make_driver(
        tmp_path, tasks, lanes_root, runner, FakeClock(), builder_alive=lambda task: False
    )
    driver.tick()
    driver.drain()
    driver.tick()
    driver.drain()
    assert len(runner.calls) == 1
    note = path.read_text()
    assert "status: doing" in note
    assert "needs_user: true" in note
    assert "lane_relaunches" not in note


def test_relaunch_respects_tier_caps_and_precedes_ready_tasks(vault):
    tmp_path, tasks, lanes_root = vault
    paths = [write_task(tasks, f"C-{i:02d}", tier=2) for i in (1, 2, 3)]
    make_lanes(tmp_path, 5)
    gates = [flip_to_doing(p) for p in paths]
    runner = FakeRunner(gate=lambda: [g() for g in gates])
    runner.results = [RC0] * 4
    driver = make_driver(
        tmp_path, tasks, lanes_root, runner, FakeClock(), builder_alive=lambda task: False
    )
    driver.tick()
    driver.drain()
    driver.tick()
    driver.drain()
    launched = [call[0][-1].split()[-1] for call in runner.calls]
    assert launched == ["C-01", "C-02", "C-01", "C-02"]
    assert "lane_relaunches" not in paths[2].read_text()


@pytest.mark.parametrize(("raw", "expected"), [('"2"', 2), ("'2'", 2), ("2", 2), ("junk", 0)])
def test_lane_relaunches_parsing(tmp_path, data_root, raw, expected):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    lines = ["---", "id: C-08", "status: doing", "tier: 2"]
    if raw is not None:
        lines.append(f"lane_relaunches: {raw}")
    lines += ["---", "Body."]
    path = tasks / "C-08.md"
    path.write_text("\n".join(lines) + "\n")
    assert parse_task_note(path).relaunches == expected


def test_lane_relaunches_absent_reads_zero(tmp_path, data_root):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    path = tasks / "C-09.md"
    path.write_text("---\nid: C-09\nstatus: doing\ntier: 2\n---\nBody.\n")
    assert parse_task_note(path).relaunches == 0
