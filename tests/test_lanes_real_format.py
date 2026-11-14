"""Real vault Task note format (synthetic copy): filename ids, bracket
blocked_by lists, quoted data_gate, wikilink values, round-trip updates."""

import json

from compendium.lanes import RunResult, _update_note, parse_task_note, ready_tasks
from fakes import FakeClock, FakeRunner, make_driver
from test_lanes_driver import make_lanes


def write_real_note(
    tasks,
    filename,
    *,
    status="todo",
    tier=3,
    blocked_by="[]",
    data_gate=None,
    extra_id=None,
):
    lines = ["---", "type: task", f"status: {status}", "stage: 4", f"tier: {tier}"]
    if extra_id:
        lines.append(f"id: {extra_id}")
    lines += [
        'story: "[[Story-E0-lanes]]"',
        'epic: "[[Epic-E0-bootstrap-and-spikes]]"',
        "project: ai-agents-compendium",
        "pr:",
        f"blocked_by: {blocked_by}",
        f"data_gate: {data_gate}" if data_gate is not None else "data_gate:",
        "wave: 0",
        "updated: 2026-11-14",
        "---",
        "Body line.",
    ]
    path = tasks / filename
    path.write_text("\n".join(lines) + "\n")
    return path


def test_id_is_filename_prefix(tmp_path, data_root):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    path = write_real_note(tasks, "C-00-bootstrap.md")
    assert parse_task_note(path).id == "C-00"


def test_id_prefix_handles_letter_number_mix(tmp_path, data_root):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    path = write_real_note(tasks, "Z-01-proof-dummy.md")
    assert parse_task_note(path).id == "Z-01"


def test_explicit_id_field_wins(tmp_path, data_root):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    path = write_real_note(tasks, "C-00-bootstrap.md", extra_id="C-77")
    assert parse_task_note(path).id == "C-77"


def test_blocked_by_bracket_list(tmp_path, data_root):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    path = write_real_note(tasks, "C-01-driver.md", blocked_by="[C-00, C-01]")
    assert parse_task_note(path).blocked_by == ["C-00", "C-01"]


def test_blocked_by_empty_list(tmp_path, data_root):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    path = write_real_note(tasks, "Z-01-proof-dummy.md", blocked_by="[]")
    assert parse_task_note(path).blocked_by == []


def test_empty_or_missing_data_gate_means_no_gate(tmp_path, data_root):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    empty = parse_task_note(write_real_note(tasks, "C-00-bootstrap.md"))
    assert empty.data_gate is None
    lines = write_real_note(tasks, "C-01-driver.md").read_text().splitlines()
    no_field = tasks / "C-01-driver.md"
    no_field.write_text(
        "\n".join(l for l in lines if not l.startswith("data_gate")) + "\n"
    )
    assert parse_task_note(no_field).data_gate is None


def test_data_gate_absolute_path(tmp_path, data_root):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    gate = data_root / "gates" / "C-10.json"
    path = write_real_note(tasks, "C-01-driver.md", blocked_by="[C-00]", data_gate=f'"{gate}"')
    task = parse_task_note(path)
    assert task.data_gate == str(gate)
    write_real_note(tasks, "C-00-bootstrap.md", status="done")
    assert [t.id for t in ready_tasks(tasks)] == []
    gate.write_text(json.dumps({"status": "PASS", "counts": {"pages": 3}}))
    assert [t.id for t in ready_tasks(tasks)] == ["C-01"]


def test_data_gate_home_path(tmp_path, data_root, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    gate = tmp_path / "learning" / "compendium-data" / "gates" / "C-10.json"
    gate.parent.mkdir(parents=True)
    gate.write_text(json.dumps({"status": "PASS"}))
    write_real_note(
        tasks,
        "C-01-driver.md",
        blocked_by="[C-00]",
        data_gate='~/learning/compendium-data/gates/C-10.json',
    )
    write_real_note(tasks, "C-00-bootstrap.md", status="done")
    assert [t.id for t in ready_tasks(tasks)] == ["C-01"]


def test_wikilink_values_do_not_break_parsing(tmp_path, data_root):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    path = write_real_note(tasks, "C-00-bootstrap.md", blocked_by="[C-01]")
    task = parse_task_note(path)
    assert task.id == "C-00"
    assert task.status == "todo"
    assert task.tier == 3
    assert task.blocked_by == ["C-01"]
    assert task.data_gate is None
    text = path.read_text()
    assert 'story: "[[Story-E0-lanes]]"' in text
    assert 'epic: "[[Epic-E0-bootstrap-and-spikes]]"' in text


def test_update_note_round_trip_keeps_frontmatter(tmp_path, data_root):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    path = write_real_note(tasks, "C-00-bootstrap.md", blocked_by="[C-01]")
    original_lines = path.read_text().splitlines()
    task = parse_task_note(path)
    _update_note(task, "done")
    text = path.read_text()
    assert "status: done" in text.splitlines()
    unchanged_expected = [l for l in original_lines if not l.startswith("status:")]
    unchanged_got = [l for l in text.splitlines() if not l.startswith("status:")]
    assert unchanged_got == unchanged_expected
    reparsed = parse_task_note(path)
    assert reparsed.status == "done"
    assert reparsed.id == "C-00"
    assert reparsed.tier == 3
    assert reparsed.blocked_by == ["C-01"]
    assert reparsed.data_gate is None


def test_escalation_file_uses_short_id(tmp_path, data_root):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    write_real_note(tasks, "Z-01-proof-dummy.md", tier=2)
    lanes_root = tmp_path / "lanes-root"
    lanes_root.mkdir()
    make_lanes(tmp_path, 5)
    runner = FakeRunner(
        results=[
            RunResult(returncode=1, stderr="lane died"),
            RunResult(stdout="DECISION: park"),
        ]
    )
    driver = make_driver(tmp_path, tasks, tmp_path / "lanes-root", runner, FakeClock())
    driver.tick()
    driver.drain()
    assert (tmp_path / "escalations" / "Z-01.md").exists()
    assert "status: parked" in (tasks / "Z-01-proof-dummy.md").read_text()


def test_end_to_end_ready_set_and_launch_command(tmp_path, data_root):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    write_real_note(tasks, "C-00-bootstrap.md", status="done", tier=2)
    write_real_note(tasks, "C-01-driver.md", tier=2, blocked_by="[C-00]")
    write_real_note(tasks, "Z-01-proof-dummy.md", tier=3, blocked_by="[]")
    lanes_root = tmp_path / "lanes-root"
    lanes_root.mkdir()
    make_lanes(tmp_path, 5)
    runner = FakeRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    assert [t.id for t in ready_tasks(tasks)] == ["C-01", "Z-01"]
    driver.tick()
    driver.drain()
    launched = [call[0][-1] for call in runner.calls]
    assert len(launched) == 2
    assert "/forge next ai-agents-compendium C-01" in launched[0]
    assert "/forge next ai-agents-compendium Z-01" in launched[1]
