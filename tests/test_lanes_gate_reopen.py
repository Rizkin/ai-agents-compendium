import json
from types import SimpleNamespace

from compendium.lanes import RunResult, parse_task_note
from conftest import write_gate, write_task
from fakes import FakeClock, FakeRunner, make_driver
from test_lanes_driver import make_lanes


def test_gate_fail_reopens_done_task_and_escalates(vault, data_root):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-04", status="done", tier=2, data_gate="C-04")
    write_gate(data_root, "C-04", {"status": "FAIL", "counts": {"failed": 2}})
    make_lanes(tmp_path, 5)
    runner = FakeRunner(results=[RunResult(stdout="DECISION: retry")])
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.check_gates()
    note = (tasks / "C-04.md").read_text()
    assert "status: todo" in note
    assert "gate FAIL counts" in note
    assert '"failed": 2' in note
    gate_cmd, gate_cwd, _env, _timeout = runner.calls[0]
    assert gate_cmd[:4] == ["claude", "-p", "--model", "opus"]
    assert "gate FAIL" in gate_cmd[4]
    assert "C-04" in gate_cmd[4]
    assert gate_cwd == str(tmp_path)
    escalation = (tmp_path / "escalations" / "C-04.md").read_text()
    assert "gate FAIL" in escalation
    assert "retry" in escalation


def test_running_lane_task_is_skipped_by_check_gates(vault, data_root):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-04", status="done", tier=2, data_gate="C-04")
    write_gate(data_root, "C-04", {"status": "FAIL", "counts": {"failed": 9}})
    make_lanes(tmp_path, 5)
    runner = FakeRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.lanes[1] = SimpleNamespace(task=parse_task_note(tasks / "C-04.md"))
    assert driver.check_gates() == []
    assert runner.calls == []
    assert "status: done" in (tasks / "C-04.md").read_text()
    assert not (tmp_path / "escalations").exists()


def test_tick_reopens_failed_gate_before_dependent_launches(vault, data_root):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-04", status="done", tier=2, data_gate="C-04")
    write_gate(data_root, "C-04", {"status": "FAIL", "counts": {"failed": 1}})
    write_task(tasks, "C-05", status="todo", blocked_by=("C-04",), tier=2)
    make_lanes(tmp_path, 5)
    runner = FakeRunner(results=[RunResult(stdout="DECISION: park")])
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    assert not any("/forge next" in call[0][-1] for call in runner.calls)
    note = (tasks / "C-04.md").read_text()
    assert "status: blocked" in note
    assert "needs_user: true" in note
    assert "gate FAIL counts" in note


def test_gate_pass_and_missing_gate_leave_done_tasks_alone(vault, data_root):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-04", status="done", tier=2, data_gate="C-04")
    write_task(tasks, "C-05", status="done", tier=2, data_gate="C-05")
    write_gate(data_root, "C-04", {"status": "PASS", "counts": {}})
    make_lanes(tmp_path, 5)
    runner = FakeRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.check_gates()
    assert runner.calls == []
    assert "status: done" in (tasks / "C-04.md").read_text()
    assert "status: done" in (tasks / "C-05.md").read_text()


def test_missing_gate_file_does_not_reopen_done_gated_task(vault, data_root):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-04", status="done", tier=2, data_gate="C-04")
    write_task(tasks, "C-05", status="todo", blocked_by=("C-04",), tier=2)
    make_lanes(tmp_path, 5)
    runner = FakeRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.check_gates()
    assert runner.calls == []
    assert "status: done" in (tasks / "C-04.md").read_text()
    assert not (tmp_path / "escalations").exists()


def test_malformed_gate_file_does_not_reopen_done_gated_task(vault, data_root):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-04", status="done", tier=2, data_gate="C-04")
    (data_root / "gates" / "C-04.json").write_text("{not json")
    make_lanes(tmp_path, 5)
    runner = FakeRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.check_gates()
    assert runner.calls == []
    assert "status: done" in (tasks / "C-04.md").read_text()
    assert not (tmp_path / "escalations").exists()


def test_gate_value_is_never_parsed_as_path(vault, data_root):
    tmp_path, tasks, lanes_root = vault
    other = data_root / "gates" / "other.json"
    write_task(
        tasks, "C-10", status="done", tier=2, data_gate=str(other)
    )
    write_gate(data_root, "C-10", {"status": "PASS", "counts": {}})
    other.write_text(json.dumps({"status": "FAIL", "counts": {"failed": 4}}))
    make_lanes(tmp_path, 5)
    runner = FakeRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.check_gates()
    assert runner.calls == []
    assert "status: done" in (tasks / "C-10.md").read_text()


def test_done_gated_task_reopens_on_canonical_gate_fail(vault, data_root):
    tmp_path, tasks, lanes_root = vault
    write_task(
        tasks, "C-10", status="done", tier=2, data_gate="/not/a/path/used.json"
    )
    write_gate(data_root, "C-10", {"status": "FAIL", "counts": {"failed": 4}})
    make_lanes(tmp_path, 5)
    runner = FakeRunner(results=[RunResult(stdout="DECISION: retry")])
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.check_gates()
    note = (tasks / "C-10.md").read_text()
    assert "status: todo" in note
    assert "gate FAIL counts" in note
    assert '"failed": 4' in note
    assert (tmp_path / "escalations" / "C-10.md").exists()
