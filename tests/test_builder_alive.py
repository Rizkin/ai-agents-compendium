from pathlib import Path

import pytest

from compendium.lanes import Task, default_builder_alive


def task(task_id="C-01"):
    return Task(
        id=task_id,
        status="doing",
        blocked_by=[],
        tier=2,
        data_gate=None,
        path=Path("/tasks/C-01.md"),
    )


@pytest.mark.parametrize("argv", [
    ["bin/build", "--task", "C-01"],
    ["./bin/build", "--task", "C-01"],
    ["/home/r/repo/bin/build", "--task", "C-01"],
    ["python3", "/home/r/repo/bin/build", "--task", "C-01"],
    ["python", "build", "--task", "C-01"],
    ["/usr/bin/python3.12", "build", "--task", "C-01"],
])
def test_build_argv_forms_match(argv):
    assert default_builder_alive(task(), argvs=[argv])


def test_task_flag_forms_match():
    assert default_builder_alive(task(), argvs=[["bin/build", "--task=C-01"]])
    assert default_builder_alive(task(), argvs=[["bin/build", "--task", "C-01"]])


@pytest.mark.parametrize("argv", [
    ["bin/build", "--worktree", "/wt/repo-C-01"],
    ["bin/build", "--worktree=/wt/repo-C-01", "--verbose"],
])
def test_worktree_forms_match(argv):
    assert default_builder_alive(task(), argvs=[argv])


def test_worktree_flag_as_last_argv_element_matches():
    assert default_builder_alive(task(), argvs=[["bin/build", "--worktree=/wt/repo-C-01"]])
    assert default_builder_alive(task(), argvs=[["bin/build", "--worktree", "/wt/repo-C-01"]])


@pytest.mark.parametrize("argv", [
    ["bin/build", "--worktree", "/wt/C-010"],
    ["bin/build", "--worktree=/wt/C-010", "--verbose"],
    ["bin/build", "--worktree", "/wt/repo-C-010"],
    ["bin/build", "--worktree", "/wt/C-01-2"],
    ["bin/build", "--worktree", "/wt/C-011"],
])
def test_worktree_id_continuation_does_not_match(argv):
    assert not default_builder_alive(task(), argvs=[argv])


@pytest.mark.parametrize("argv", [
    ["bin/build", "--worktree", "/vault/ai-agents-compendium-lane5-C-01"],
    ["bin/build", "--worktree=/vault/ai-agents-compendium-lane5-C-01"],
    ["bin/build", "--worktree", "/vault/lane-clone-C-01"],
    ["bin/build", "--worktree", "/wt/C-01"],
    ["bin/build", "--worktree", "/wt/C-01-old"],
])
def test_worktree_id_as_trailing_token_matches(argv):
    assert default_builder_alive(task(), argvs=[argv])


def test_other_task_does_not_match():
    assert not default_builder_alive(task(), argvs=[["bin/build", "--task", "C-02"]])
    assert not default_builder_alive(task(), argvs=[["bin/build", "--task=C-02"]])
    assert not default_builder_alive(task(), argvs=[["bin/build", "--worktree=/wt/C-02"]])


def test_non_build_argv_does_not_match():
    assert not default_builder_alive(task(), argvs=[["bash", "build", "--task", "C-01"]])
    assert not default_builder_alive(task(), argvs=[["claude", "-p", "--task", "C-01"]])
    assert not default_builder_alive(task(), argvs=[["bin/build"]])
    assert not default_builder_alive(task(), argvs=[])
