import json

import pytest


@pytest.fixture
def data_root(tmp_path, monkeypatch):
    root = tmp_path / "compendium-data"
    (root / "gates").mkdir(parents=True)
    monkeypatch.setenv("COMPENDIUM_DATA", str(root))
    return root


@pytest.fixture
def vault(tmp_path, data_root):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    lanes_root = tmp_path / "lanes-root"
    lanes_root.mkdir()
    return tmp_path, tasks, lanes_root


def write_gate(root, task_id, payload):
    path = root / "gates" / f"{task_id}.json"
    path.write_text(json.dumps(payload))
    return path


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
