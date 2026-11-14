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


def write_task(
    tasks,
    task_id,
    status="todo",
    blocked_by=(),
    tier=2,
    data_gate=None,
    escalations=None,
    needs_user=None,
    blocked_reason=None,
    relaunches=None,
    blank_line=False,
):
    lines = [
        "---",
        f"id: {task_id}",
        f"status: {status}",
        f"blocked_by: {', '.join(blocked_by)}",
        f"tier: {tier}",
    ]
    if relaunches is not None:
        lines.append(f"lane_relaunches: {relaunches}")
    if escalations is not None:
        lines.append(f"escalations: {escalations}")
    if needs_user is not None:
        lines.append(f"needs_user: {'true' if needs_user else 'false'}")
    if blocked_reason is not None:
        lines.append(f'blocked_reason: "{blocked_reason}"')
    if data_gate:
        lines.append(f"data_gate: {data_gate}")
    lines += ["---"] + ([""] if blank_line else []) + [f"# {task_id}", "notes body"]
    path = tasks / f"{task_id}.md"
    path.write_text("\n".join(lines) + "\n")
    return path
