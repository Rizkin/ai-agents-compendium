import pytest

from compendium.lanes import parse_task_note, ready_tasks
from conftest import write_gate


@pytest.fixture
def vault(tmp_path, data_root):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    return tmp_path, tasks


def write_task(tasks, task_id, status="todo", blocked_by=(), tier=2, data_gate=None):
    lines = [
        "---",
        f"id: {task_id}",
        f"status: {status}",
        f"blocked_by: {', '.join(blocked_by)}",
        f"tier: {tier}",
    ]
    if data_gate:
        lines.append(f"data_gate: {data_gate}")
    lines += ["---", f"# {task_id}", "notes body"]
    path = tasks / f"{task_id}.md"
    path.write_text("\n".join(lines) + "\n")
    return path


def test_parse_task_note_fields(vault):
    _, tasks = vault
    path = write_task(tasks, "C-03", status="todo", blocked_by=["C-01", "C-02"], tier=3)
    task = parse_task_note(path)
    assert task.id == "C-03"
    assert task.status == "todo"
    assert task.blocked_by == ["C-01", "C-02"]
    assert task.tier == 3
    assert task.data_gate is None


def test_ready_requires_all_blocked_by_done(vault):
    _, tasks = vault
    write_task(tasks, "C-01", status="done")
    write_task(tasks, "C-02", status="todo")
    write_task(tasks, "C-03", status="todo", blocked_by=["C-01", "C-02"])
    tasks_ready = ready_tasks(tasks)
    assert [t.id for t in tasks_ready] == ["C-02"]


def test_ready_when_blocked_by_done_and_gate_pass(vault, data_root):
    _, tasks = vault
    write_task(tasks, "C-01", status="done")
    write_task(tasks, "C-03", status="todo", blocked_by=["C-01"], data_gate="C-01")
    write_gate(data_root, "C-01", {"status": "PASS", "counts": {"pages": 5}})
    assert [t.id for t in ready_tasks(tasks)] == ["C-03"]


def test_not_ready_when_gate_fails_or_missing(vault, data_root):
    _, tasks = vault
    write_task(tasks, "C-01", status="done")
    write_task(tasks, "C-03", status="todo", blocked_by=["C-01"], data_gate="C-01")
    write_gate(data_root, "C-01", {"status": "FAIL", "counts": {}})
    assert ready_tasks(tasks) == []


def test_no_dependencies_is_ready(vault):
    _, tasks = vault
    write_task(tasks, "C-05", status="todo")
    assert [t.id for t in ready_tasks(tasks)] == ["C-05"]
