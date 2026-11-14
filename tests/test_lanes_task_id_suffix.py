import pytest

from compendium.lanes import TASK_ID_RE, _update_note, load_tasks, parse_task_note, ready_tasks


@pytest.mark.parametrize(
    ("stem", "expected"),
    [
        ("C-00-bootstrap", "C-00"),
        ("C-00c-lane-exit-safety-net", "C-00c"),
        ("C-01-spike-x", "C-01"),
        ("Z-02-proof-dummy", "Z-02"),
        ("C-00", "C-00"),
    ],
)
def test_task_id_re_keeps_suffix(stem, expected):
    assert TASK_ID_RE.match(stem).group(0) == expected


def _write_note(tasks, filename, status, blocked_by=(), tier=2):
    lines = [
        "---",
        f"status: {status}",
        f"blocked_by: [{', '.join(blocked_by)}]",
        f"tier: {tier}",
        "---",
        "",
        "# note",
    ]
    path = tasks / filename
    path.write_text("\n".join(lines) + "\n")
    return path


def test_suffix_ids_distinct_and_ready(tmp_path, data_root):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    _write_note(tasks, "C-00-bootstrap.md", "done")
    _write_note(tasks, "C-00c-lane-exit-safety-net.md", "doing")
    _write_note(tasks, "C-01-spike.md", "todo", blocked_by=["C-00"])
    loaded = load_tasks(tasks)
    ids = {t.id for t in loaded}
    assert ids == {"C-00", "C-00c", "C-01"}
    assert len(ids) == len(loaded)
    assert [t.id for t in ready_tasks(tasks)] == ["C-01"]


def test_update_note_targets_suffix_note_not_base(tmp_path):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    base = _write_note(tasks, "C-00-bootstrap.md", "done")
    base_text = base.read_text()
    suffixed = _write_note(tasks, "C-00c-lane-exit-safety-net.md", "doing")
    task = parse_task_note(suffixed)
    _update_note(task, "blocked", needs_user=True, blocked_reason="HARD: test")
    assert "status: blocked" in suffixed.read_text()
    assert base.read_text() == base_text
    assert parse_task_note(base).status == "done"
