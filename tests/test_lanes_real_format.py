import json

import pytest

from compendium.lanes import (
    RunResult,
    _update_note,
    apply_decision,
    parse_task_note,
    ready_tasks,
)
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
    escalations=None,
    needs_user=None,
    blocked_reason=None,
    blank_line=False,
):
    lines = ["---", "type: task", f"status: {status}", "stage: 4", f"tier: {tier}"]
    if escalations is not None:
        lines.append(f"escalations: {escalations}")
    if needs_user is not None:
        lines.append(f"needs_user: {'true' if needs_user else 'false'}")
    if blocked_reason is not None:
        lines.append(f'blocked_reason: "{blocked_reason}"')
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
    ]
    if blank_line:
        lines.append("")
    lines.append("Body line.")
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


def test_data_gate_marker_is_not_a_path(tmp_path, data_root):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    weird = f'"{data_root / "gates" / "elsewhere.json"}"'
    path = write_real_note(tasks, "C-01-driver.md", blocked_by="[C-00]", data_gate=weird)
    assert parse_task_note(path).data_gate == str(data_root / "gates" / "elsewhere.json")


def test_own_gate_no_gate_file_ready_when_blockers_done(tmp_path, data_root):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    write_real_note(tasks, "C-00-bootstrap.md", status="done", tier=2)
    write_real_note(
        tasks, "C-10-stage.md", tier=2, blocked_by="[C-00]", data_gate="stage-4"
    )
    assert [t.id for t in ready_tasks(tasks)] == ["C-10"]


def test_dependent_blocked_by_gated_task_gate_missing_or_fail(tmp_path, data_root):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    write_real_note(
        tasks, "C-10-stage.md", status="done", tier=2, data_gate="stage-4"
    )
    write_real_note(tasks, "C-11-next.md", tier=2, blocked_by="[C-10]")
    assert [t.id for t in ready_tasks(tasks)] == []
    (data_root / "gates" / "C-10.json").write_text(
        json.dumps({"status": "FAIL", "counts": {}})
    )
    assert [t.id for t in ready_tasks(tasks)] == []
    (data_root / "gates" / "C-10.json").write_text(json.dumps({"status": "PASS"}))
    assert [t.id for t in ready_tasks(tasks)] == ["C-11"]


def test_data_root_override_relocates_gate_lookup(tmp_path, monkeypatch):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    first = tmp_path / "first-data"
    second = tmp_path / "second-data"
    for root in (first, second):
        (root / "gates").mkdir(parents=True)
    write_real_note(
        tasks, "C-10-stage.md", status="done", tier=2, data_gate="stage-4"
    )
    write_real_note(tasks, "C-11-next.md", tier=2, blocked_by="[C-10]")
    (first / "gates" / "C-10.json").write_text(json.dumps({"status": "PASS"}))
    monkeypatch.setenv("COMPENDIUM_DATA", str(first))
    assert [t.id for t in ready_tasks(tasks)] == ["C-11"]
    monkeypatch.setenv("COMPENDIUM_DATA", str(second))
    assert [t.id for t in ready_tasks(tasks)] == []


def test_new_fields_parse_on_real_format_note(tmp_path, data_root):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    path = write_real_note(
        tasks,
        "C-02-budget.md",
        escalations=2,
        needs_user=True,
        blocked_reason="HARD: Opus decided park",
    )
    task = parse_task_note(path)
    assert task.id == "C-02"
    assert task.escalations == 2
    assert task.needs_user is True
    assert task.blocked_reason == "HARD: Opus decided park"


def test_new_fields_default_when_absent(tmp_path, data_root):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    path = write_real_note(tasks, "C-03-plain.md")
    task = parse_task_note(path)
    assert task.escalations == 0
    assert task.needs_user is False
    assert task.blocked_reason is None


def test_escalations_non_digit_reads_zero_and_needs_user_case(tmp_path, data_root):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    path = write_real_note(tasks, "C-04-junk.md", escalations="many", needs_user=True)
    task = parse_task_note(path)
    assert task.escalations == 0
    assert task.needs_user is True


@pytest.mark.parametrize("blank_line", [False, True])
def test_update_note_inserts_new_frontmatter_keys(tmp_path, data_root, blank_line):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    path = write_real_note(tasks, "C-05-insert.md", blank_line=blank_line)
    task = parse_task_note(path)
    _update_note(task, "blocked", needs_user=True, blocked_reason="HARD: x", escalations=1)
    lines = path.read_text().splitlines()
    closing = lines.index("---", 1)
    frontmatter = lines[: closing + 1]
    assert "escalations: 1" in frontmatter
    assert "needs_user: true" in frontmatter
    assert 'blocked_reason: "HARD: x"' in frontmatter
    assert frontmatter[-1] == "---"
    body = ["", "Body line."] if blank_line else ["Body line."]
    assert lines[closing + 1 :] == body


@pytest.mark.parametrize("blank_line", [False, True])
def test_update_note_new_keys_reparse_from_frontmatter(tmp_path, data_root, blank_line):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    path = write_real_note(tasks, "C-07-reparse.md", blank_line=blank_line)
    task = parse_task_note(path)
    _update_note(
        task,
        "blocked",
        escalations=1,
        needs_user=True,
        blocked_reason="HARD: gate FAIL",
    )
    parsed = parse_task_note(path)
    assert parsed.status == "blocked"
    assert parsed.escalations == 1
    assert parsed.needs_user is True
    assert parsed.blocked_reason == "HARD: gate FAIL"


def _frontmatter_of(path):
    lines = path.read_text().splitlines()
    closing = lines.index("---", 1)
    return lines[: closing + 1]


@pytest.mark.parametrize("blank_line", [False, True])
def test_lane_exit_hard_block_adds_keys_once_without_preexisting_line(
    tmp_path, data_root, blank_line
):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    path = write_real_note(tasks, "C-10-lane-exit.md", blank_line=blank_line)
    task = parse_task_note(path)
    _update_note(task, "doing", relaunches=1)
    fresh = parse_task_note(path)
    _update_note(
        fresh,
        "blocked",
        needs_user=True,
        blocked_reason="HARD: lane keeps exiting mid-Task",
    )
    frontmatter = _frontmatter_of(path)
    assert frontmatter.count('blocked_reason: "HARD: lane keeps exiting mid-Task"') == 1
    assert frontmatter.count("needs_user: true") == 1
    assert frontmatter.count("lane_relaunches: 1") == 1
    assert not any(line.startswith("escalations:") for line in frontmatter)
    parsed = parse_task_note(path)
    assert parsed.status == "blocked"
    assert parsed.blocked_reason == "HARD: lane keeps exiting mid-Task"
    assert parsed.needs_user is True
    assert parsed.relaunches == 1


@pytest.mark.parametrize("blank_line", [False, True])
def test_apply_decision_park_adds_keys_once_without_preexisting_line(
    tmp_path, data_root, blank_line
):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    path = write_real_note(tasks, "C-11-park.md", blank_line=blank_line)
    task = parse_task_note(path)
    apply_decision(task, "park")
    frontmatter = _frontmatter_of(path)
    assert frontmatter.count('blocked_reason: "HARD: Opus decided park"') == 1
    assert frontmatter.count("needs_user: true") == 1
    assert not any(line.startswith("escalations:") for line in frontmatter)
    assert not any(line.startswith("lane_relaunches:") for line in frontmatter)
    parsed = parse_task_note(path)
    assert parsed.status == "blocked"
    assert parsed.blocked_reason == "HARD: Opus decided park"
    assert parsed.needs_user is True


@pytest.mark.parametrize("blank_line", [False, True])
def test_update_note_replaces_existing_new_frontmatter_keys(
    tmp_path, data_root, blank_line
):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    path = write_real_note(
        tasks,
        "C-06-replace.md",
        escalations=1,
        needs_user=False,
        blocked_reason="HARD: old",
        blank_line=blank_line,
    )
    task = parse_task_note(path)
    _update_note(task, "todo", escalations=2)
    lines = path.read_text().splitlines()
    assert lines.count("escalations: 2") == 1
    assert lines.count("needs_user: false") == 1
    assert lines.count('blocked_reason: "HARD: old"') == 1
    assert "escalations: 1" not in lines


@pytest.mark.parametrize(
    ("escalations_raw", "needs_user_raw", "expected"),
    [
        ('"7"', '"true"', 7),
        ("'7'", "'true'", 7),
        ("7", "true", 7),
        ('" 7 "', "TRUE", 7),
    ],
)
def test_quoted_and_padded_escalations_and_needs_user_parse(
    tmp_path, data_root, escalations_raw, needs_user_raw, expected
):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    path = tasks / "C-08-quoted.md"
    path.write_text(
        "---\n"
        "id: C-08\n"
        "status: todo\n"
        "tier: 2\n"
        f"escalations: {escalations_raw}\n"
        f"needs_user: {needs_user_raw}\n"
        "---\n"
        "Body.\n"
    )
    task = parse_task_note(path)
    assert task.escalations == expected
    assert task.needs_user is True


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
    assert "status: blocked" in (tasks / "Z-01-proof-dummy.md").read_text()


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
