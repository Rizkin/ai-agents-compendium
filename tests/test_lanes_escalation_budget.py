import pytest

from compendium.lanes import RunResult, main, parse_task_note
from conftest import write_gate, write_task
from fakes import FakeClock, FakeRunner, make_driver
from test_lanes_driver import make_lanes


def opus_calls(runner):
    return [c for c in runner.calls if c[0][3] == "opus"]


def budget_task(vault, **note_kwargs):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-01", tier=2, **note_kwargs)
    make_lanes(tmp_path, 5)
    return tmp_path, tasks, lanes_root


def test_first_failure_calls_opus_once_and_counts_escalation(vault):
    tmp_path, tasks, lanes_root = budget_task(vault)
    runner = FakeRunner(
        results=[RunResult(returncode=1), RunResult(stdout="DECISION: retry")]
    )
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    assert len(opus_calls(runner)) == 1
    note = (tasks / "C-01.md").read_text()
    assert "escalations: 1" in note
    assert "status: todo" in note


def test_second_failure_hard_blocks_with_zero_opus_calls(vault):
    tmp_path, tasks, lanes_root = budget_task(vault)
    runner = FakeRunner(
        results=[
            RunResult(returncode=1),
            RunResult(stdout="DECISION: retry"),
            RunResult(returncode=1),
        ]
    )
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    driver.tick()
    driver.drain()
    assert len(opus_calls(runner)) == 1
    note = (tasks / "C-01.md").read_text()
    assert "status: blocked" in note
    assert 'blocked_reason: "HARD: failed again after its one Opus decision"' in note
    assert "needs_user: true" in note
    assert "escalations: 1" in note
    escalation = (tmp_path / "escalations" / "C-01.md").read_text()
    assert "hard: true" in escalation


def test_hard_blocked_task_never_escalated_again_on_later_ticks(vault):
    tmp_path, tasks, lanes_root = budget_task(vault)
    runner = FakeRunner(
        results=[
            RunResult(returncode=1),
            RunResult(stdout="DECISION: retry"),
            RunResult(returncode=1),
        ]
    )
    clock = FakeClock()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, clock)
    driver.tick()
    driver.drain()
    driver.tick()
    driver.drain()
    clock.t += 301
    driver.tick()
    driver.drain()
    assert len(opus_calls(runner)) == 1
    assert len(runner.calls) == 3


@pytest.mark.parametrize("word", ["split", "re-spec", "park"])
def test_one_shot_decision_words_become_hard_errors(vault, word):
    tmp_path, tasks, lanes_root = budget_task(vault)
    runner = FakeRunner(
        results=[RunResult(returncode=1), RunResult(stdout=f"DECISION: {word}")]
    )
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    assert len(opus_calls(runner)) == 1
    note = (tasks / "C-01.md").read_text()
    assert "status: blocked" in note
    assert f'blocked_reason: "HARD: Opus decided {word}"' in note
    assert "needs_user: true" in note
    assert "escalations: 1" in note
    escalation = (tmp_path / "escalations" / "C-01.md").read_text()
    assert "hard: true" in escalation
    assert f"decision: {word}" in escalation


def test_unparseable_decision_is_hard_error(vault):
    tmp_path, tasks, lanes_root = budget_task(vault)
    runner = FakeRunner(
        results=[RunResult(returncode=1), RunResult(stdout="42")]
    )
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    note = (tasks / "C-01.md").read_text()
    assert "status: blocked" in note
    assert 'blocked_reason: "HARD: Opus decided unparseable"' in note
    assert "needs_user: true" in note
    escalation = (tmp_path / "escalations" / "C-01.md").read_text()
    assert "hard: true" in escalation
    assert "UNPARSEABLE" in escalation


def test_re_tier_relaunches_and_counts(vault):
    tmp_path, tasks, lanes_root = budget_task(vault)
    runner = FakeRunner(
        results=[RunResult(returncode=1), RunResult(stdout="DECISION: re-tier")]
    )
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    note = (tasks / "C-01.md").read_text()
    assert "status: todo" in note
    assert "tier: 3" in note
    assert "escalations: 1" in note


def test_needs_user_task_is_never_launched_but_independent_one_is(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-01", tier=2, needs_user=True)
    write_task(tasks, "C-02", tier=2)
    make_lanes(tmp_path, 5)
    runner = FakeRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    launched = [c[0][-1] for c in runner.calls]
    assert launched == ["/forge next ai-agents-compendium C-02"]


def test_needs_user_task_lane_failure_is_never_escalated(vault):
    tmp_path, tasks, lanes_root = budget_task(vault, needs_user=True)
    runner = FakeRunner(results=[RunResult(returncode=1)])
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    assert opus_calls(runner) == []
    note = (tasks / "C-01.md").read_text()
    assert "blocked_reason" not in note
    assert "escalations" not in note
    assert not (tmp_path / "escalations").exists()


def test_needs_user_done_task_skipped_by_check_gates(vault, data_root):
    tmp_path, tasks, lanes_root = vault
    write_task(
        tasks, "C-04", status="done", tier=2, data_gate="C-04", needs_user=True
    )
    write_gate(data_root, "C-04", {"status": "FAIL", "counts": {"failed": 9}})
    make_lanes(tmp_path, 5)
    runner = FakeRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.check_gates()
    assert runner.calls == []
    assert "status: done" in (tasks / "C-04.md").read_text()
    assert not (tmp_path / "escalations").exists()


def test_needs_you_section_lists_blocked_reason(vault):
    tmp_path, tasks, lanes_root = budget_task(vault)
    runner = FakeRunner(
        results=[RunResult(returncode=1), RunResult(stdout="DECISION: park")]
    )
    clock = FakeClock()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, clock)
    driver.tick()
    driver.drain()
    clock.t += 301
    driver.tick()
    content = (tmp_path / "lanes" / "_status.md").read_text()
    assert "## Needs you" in content
    assert "- C-01: HARD: Opus decided park" in content


def test_needs_you_section_absent_when_empty(vault):
    tmp_path, tasks, lanes_root = budget_task(vault)
    runner = FakeRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    content = (tmp_path / "lanes" / "_status.md").read_text()
    assert "## Needs you" not in content


def test_cli_status_prints_snapshot_including_needs_you(tmp_path, capsys):
    (tmp_path / "lanes").mkdir()
    (tmp_path / "lanes" / "_status.md").write_text(
        "## Needs you\n- C-01: HARD: Opus decided park\n"
    )
    assert main(["status", "--vault", str(tmp_path)]) == 0
    assert "- C-01: HARD: Opus decided park" in capsys.readouterr().out


def test_gate_fail_first_time_escalates_once_then_todo(vault, data_root):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-04", status="done", tier=2, data_gate="C-04")
    write_gate(data_root, "C-04", {"status": "FAIL", "counts": {"failed": 2}})
    make_lanes(tmp_path, 5)
    runner = FakeRunner(results=[RunResult(stdout="DECISION: retry")])
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.check_gates()
    note = (tasks / "C-04.md").read_text()
    assert "status: todo" in note
    assert "escalations: 1" in note
    assert "gate FAIL counts" in note
    assert len(opus_calls(runner)) == 1


def test_escalation_count_written_before_opus_call_survives_crash(vault):
    tmp_path, tasks, lanes_root = budget_task(vault)
    opus_cmds = []

    class CrashingRunner:
        def run(self, cmd, cwd, env=None, timeout=None):
            if cmd[3] == "opus":
                opus_cmds.append(list(cmd))
                note = (tasks / "C-01.md").read_text()
                assert "escalations: 1" in note
                raise RuntimeError("driver died mid-call")
            return RunResult(returncode=1)

    driver = make_driver(
        tmp_path, tasks, lanes_root, CrashingRunner(), FakeClock()
    )
    with pytest.raises(RuntimeError):
        driver.tick()
        driver.drain()
    assert len(opus_cmds) == 1
    assert "escalations: 1" in (tasks / "C-01.md").read_text()

    restarted_runner = FakeRunner(results=[RunResult(returncode=1)])
    restarted = make_driver(
        tmp_path, tasks, lanes_root, restarted_runner, FakeClock()
    )
    restarted.tick()
    restarted.drain()
    assert opus_calls(restarted_runner) == []
    note = (tasks / "C-01.md").read_text()
    assert "status: blocked" in note
    assert "needs_user: true" in note
    assert "escalations: 1" in note


def test_needs_you_lists_todo_task_with_needs_user(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-01", tier=2, needs_user=True)
    make_lanes(tmp_path, 5)
    runner = FakeRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    content = (tmp_path / "lanes" / "_status.md").read_text()
    assert "## Needs you" in content
    assert "- C-01: needs_user set" in content


@pytest.mark.parametrize("blank_line", [False, True])
def test_budget_enforced_end_to_end_with_blank_line_note(vault, blank_line):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-01", tier=2, blank_line=blank_line)
    make_lanes(tmp_path, 5)
    runner = FakeRunner(
        results=[
            RunResult(returncode=1),
            RunResult(stdout="DECISION: retry"),
            RunResult(returncode=1),
        ]
    )
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    assert len(opus_calls(runner)) == 1
    task = parse_task_note(tasks / "C-01.md")
    assert task.status == "todo"
    assert task.escalations == 1
    driver.tick()
    driver.drain()
    assert len(opus_calls(runner)) == 1
    task = parse_task_note(tasks / "C-01.md")
    assert task.status == "blocked"
    assert task.needs_user is True
    assert task.blocked_reason == "HARD: failed again after its one Opus decision"


def test_second_failure_appends_record_instead_of_overwriting(vault):
    tmp_path, tasks, lanes_root = budget_task(vault)
    runner = FakeRunner(
        results=[
            RunResult(returncode=1),
            RunResult(stdout="DECISION: retry"),
            RunResult(returncode=1),
        ]
    )
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    driver.tick()
    driver.drain()
    content = (tmp_path / "escalations" / "C-01.md").read_text()
    assert "record: 1" in content
    assert "record: 2" in content
    assert "\n---\n" in content
    assert content.count("lane failed") == 2
    assert content.count("decision: retry") == 1
    assert "budget spent" in content


def test_gate_fail_at_budget_hard_blocks_without_opus(vault, data_root):
    tmp_path, tasks, lanes_root = vault
    write_task(
        tasks,
        "C-04",
        status="done",
        tier=2,
        data_gate="C-04",
        escalations=1,
    )
    write_gate(data_root, "C-04", {"status": "FAIL", "counts": {"failed": 3}})
    make_lanes(tmp_path, 5)
    runner = FakeRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.check_gates()
    assert opus_calls(runner) == []
    note = (tasks / "C-04.md").read_text()
    assert "status: blocked" in note
    assert 'blocked_reason: "HARD: failed again after its one Opus decision"' in note
    assert "needs_user: true" in note
    assert "gate FAIL counts" in note
    escalation = (tmp_path / "escalations" / "C-04.md").read_text()
    assert "hard: true" in escalation
