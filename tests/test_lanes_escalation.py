import pytest

from compendium.lanes import RunResult
from conftest import write_task
from fakes import FakeClock, FakeRunner, make_driver
from test_lanes_driver import make_lanes


@pytest.fixture
def one_task(vault):
    tmp_path, tasks, _lanes_root = vault
    write_task(tasks, "C-01", tier=2)
    make_lanes(tmp_path, 5)
    return vault


def test_failure_escalates_to_opus_and_writes_retry_decision(one_task):
    tmp_path, tasks, lanes_root = one_task
    runner = FakeRunner(
        results=[
            RunResult(returncode=1, stdout="", stderr="claude died"),
            RunResult(stdout="DECISION: retry"),
        ]
    )
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    opus_cmd, opus_cwd, _env, opus_timeout = runner.calls[1]
    assert opus_cmd[:4] == ["claude", "-p", "--model", "opus"]
    assert "C-01" in opus_cmd[4]
    assert "claude died" in opus_cmd[4]
    assert opus_cwd == str(tmp_path)
    assert opus_timeout == 1800
    escalation = (tmp_path / "escalations" / "C-01.md").read_text()
    assert "lane failed" in escalation
    assert "retry" in escalation


def test_timeout_escalation_names_timeout(one_task):
    tmp_path, tasks, lanes_root = one_task
    runner = FakeRunner(
        results=[
            RunResult(returncode=124, timed_out=True, stderr="killed"),
            RunResult(stdout="DECISION: park"),
        ]
    )
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    opus_prompt = runner.calls[1][0][4]
    assert "timed out" in opus_prompt
    note = (tasks / "C-01.md").read_text()
    assert "status: blocked" in note
    assert 'blocked_reason: "HARD: Opus decided park"' in note
    assert "needs_user: true" in note


def test_re_tier_decision_flips_tier(one_task):
    tmp_path, tasks, lanes_root = one_task
    runner = FakeRunner(
        results=[RunResult(returncode=1), RunResult(stdout="DECISION: re-tier")]
    )
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    note = (tasks / "C-01.md").read_text()
    assert "tier: 3" in note
    assert "status: todo" in note


def test_split_decision_blocks_task(one_task):
    tmp_path, tasks, lanes_root = one_task
    runner = FakeRunner(
        results=[RunResult(returncode=1), RunResult(stdout="DECISION: split")]
    )
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    assert "status: blocked" in (tasks / "C-01.md").read_text()


def test_negation_reply_without_decision_line_does_not_retry(one_task):
    tmp_path, tasks, lanes_root = one_task
    runner = FakeRunner(
        results=[
            RunResult(returncode=1),
            RunResult(stdout="Do not retry; park the task instead."),
        ]
    )
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    assert "status: blocked" in (tasks / "C-01.md").read_text()
    escalation = (tmp_path / "escalations" / "C-01.md").read_text()
    assert "UNPARSEABLE" in escalation


def test_explicit_decision_line_wins_over_mentioned_words(one_task):
    tmp_path, tasks, lanes_root = one_task
    runner = FakeRunner(
        results=[
            RunResult(returncode=1),
            RunResult(stdout="DECISION: park\nLater prose mentions retry; it must not win."),
        ]
    )
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    opus_prompt = runner.calls[1][0][4]
    assert "DECISION:" in opus_prompt
    assert "status: blocked" in (tasks / "C-01.md").read_text()
    escalation = (tmp_path / "escalations" / "C-01.md").read_text()
    assert "decision: park" in escalation


def test_unparseable_opus_reply_records_unparseable_and_hard_blocks(one_task):
    tmp_path, tasks, lanes_root = one_task
    runner = FakeRunner(
        results=[RunResult(returncode=1), RunResult(stdout="42")]
    )
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    escalation = (tmp_path / "escalations" / "C-01.md").read_text()
    assert "UNPARSEABLE" in escalation
    note = (tasks / "C-01.md").read_text()
    assert "status: blocked" in note
    assert 'blocked_reason: "HARD: Opus decided unparseable"' in note


def test_success_does_not_escalate(one_task):
    tmp_path, tasks, lanes_root = one_task
    runner = FakeRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    assert len(runner.calls) == 1
    assert not (tmp_path / "escalations").exists()


def test_escalation_records_lane_rc_and_opus_rc_separately(one_task):
    tmp_path, tasks, lanes_root = one_task
    runner = FakeRunner(
        results=[
            RunResult(returncode=3, stdout="", stderr="boom"),
            RunResult(stdout="DECISION: park"),
        ]
    )
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    escalation = (tmp_path / "escalations" / "C-01.md").read_text()
    assert "lane rc=3" in escalation
    assert "Opus rc=0" in escalation
    assert "(rc=" not in escalation


def test_park_escalation_records_reason(one_task):
    tmp_path, tasks, lanes_root = one_task
    runner = FakeRunner(
        results=[RunResult(returncode=1), RunResult(stdout="DECISION: park")]
    )
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    escalation = (tmp_path / "escalations" / "C-01.md").read_text()
    assert "reason: park" in escalation
    assert "status: blocked" in (tasks / "C-01.md").read_text()


def test_park_reason_is_unparseable_when_reply_has_no_decision(one_task):
    tmp_path, tasks, lanes_root = one_task
    runner = FakeRunner(results=[RunResult(returncode=1), RunResult(stdout="42")])
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    escalation = (tmp_path / "escalations" / "C-01.md").read_text()
    assert "reason: unparseable" in escalation


def test_park_reason_keeps_parsed_off_list_word(one_task):
    tmp_path, tasks, lanes_root = one_task
    runner = FakeRunner(
        results=[RunResult(returncode=1), RunResult(stdout="DECISION: pause")]
    )
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    escalation = (tmp_path / "escalations" / "C-01.md").read_text()
    assert "reason: pause" in escalation
    assert "status: blocked" in (tasks / "C-01.md").read_text()
