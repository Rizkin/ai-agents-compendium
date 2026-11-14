from compendium.lanes import (
    ESCALATION_RETRY_BACKOFF_S,
    MAX_ESCALATION_CALL_FAILURES,
    RunResult,
    lane_command,
    parse_task_note,
    redact_stderr,
)
from conftest import write_task
from fakes import FakeClock, FakeRunner, make_driver
from test_lanes_driver import make_lanes

LANE_FAIL = RunResult(returncode=1)
OPUS_DOWN = RunResult(returncode=1, stderr="Error: upstream unavailable")


def opus_calls(runner):
    return [c for c in runner.calls if c[0][3] == "opus"]


def lane_calls(runner):
    return [c for c in runner.calls if c[0][3] != "opus"]


def setup(vault, results, **note_kwargs):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-01", tier=2, **note_kwargs)
    make_lanes(tmp_path, 5)
    runner = FakeRunner(results=results)
    clock = FakeClock()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, clock)
    return tmp_path, tasks, runner, clock, driver


def step(driver):
    driver.tick()
    driver.drain()


def test_failed_opus_call_is_not_a_decision_and_costs_no_escalation(vault):
    _tmp_path, tasks, runner, _clock, driver = setup(vault, [LANE_FAIL, OPUS_DOWN])
    step(driver)
    note = parse_task_note(tasks / "C-01.md")
    assert len(opus_calls(runner)) == 1
    assert note.escalations == 0
    assert note.needs_user is False
    assert note.blocked_reason is None
    assert note.status == "todo"


def test_failed_call_writes_redacted_stderr_into_escalation_note(vault):
    secret = "sk-" + "ant-abcdef1234567890abcdef"
    down = RunResult(
        returncode=1,
        stderr="auth failed\nANTHROPIC_AUTH_" + "TOKEN=" + secret + "\nBear" + "er " + secret + "\nusage limit",
    )
    tmp_path, _tasks, _runner, _clock, driver = setup(vault, [LANE_FAIL, down])
    step(driver)
    text = (tmp_path / "escalations" / "C-01.md").read_text()
    assert "Opus call failed, rc=1" in text
    assert "auth failed" in text
    assert "usage limit" in text
    assert secret not in text
    assert "hard: true" not in text
    assert "UNPARSEABLE" not in text


def test_task_is_held_during_backoff_even_when_note_says_todo(vault):
    _tmp_path, _tasks, runner, clock, driver = setup(vault, [LANE_FAIL, OPUS_DOWN])
    step(driver)
    clock.t += ESCALATION_RETRY_BACKOFF_S[0] - 1
    step(driver)
    assert len(lane_calls(runner)) == 1
    assert len(opus_calls(runner)) == 1


def test_retry_after_backoff_applies_decision_and_counts_it(vault):
    _tmp_path, tasks, runner, clock, driver = setup(
        vault, [LANE_FAIL, OPUS_DOWN, RunResult(stdout="DECISION: retry")]
    )
    step(driver)
    clock.t += ESCALATION_RETRY_BACKOFF_S[0] + 1
    driver.tick()
    assert len(opus_calls(runner)) == 2
    note = parse_task_note(tasks / "C-01.md")
    assert note.escalations == 1
    assert note.status == "todo"
    assert note.needs_user is False
    driver.drain()


def test_three_failed_calls_block_with_visible_cause(vault):
    results = [LANE_FAIL, OPUS_DOWN, OPUS_DOWN, OPUS_DOWN]
    tmp_path, tasks, runner, clock, driver = setup(vault, results)
    step(driver)
    for delay in ESCALATION_RETRY_BACKOFF_S:
        clock.t += delay + 1
        step(driver)
    assert MAX_ESCALATION_CALL_FAILURES == 3
    assert len(opus_calls(runner)) == 3
    note = parse_task_note(tasks / "C-01.md")
    assert note.status == "blocked"
    assert note.needs_user is True
    assert note.blocked_reason == "HARD: Opus escalation unavailable"
    assert note.escalations == 0
    text = (tmp_path / "escalations" / "C-01.md").read_text()
    assert text.count("Opus call failed, rc=1") == 3
    assert "hard: true" in text
    clock.t += 100_000
    step(driver)
    assert len(opus_calls(runner)) == 3
    assert len(lane_calls(runner)) == 1


def test_oserror_from_runner_counts_as_failed_call(vault):
    class Runner(FakeRunner):
        def run(self, cmd, cwd, env=None, timeout=None):
            if cmd[3] == "opus":
                self.calls.append((list(cmd), str(cwd), env, timeout))
                raise OSError("no such file")
            return super().run(cmd, cwd, env, timeout)

    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-01", tier=2)
    make_lanes(tmp_path, 5)
    runner = Runner(results=[LANE_FAIL])
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    step(driver)
    note = parse_task_note(tasks / "C-01.md")
    assert note.escalations == 0
    assert note.blocked_reason is None
    assert "rc=127" in (tmp_path / "escalations" / "C-01.md").read_text()


def test_timed_out_call_counts_as_failed_call(vault):
    timed_out = RunResult(returncode=124, timed_out=True)
    tmp_path, tasks, _runner, _clock, driver = setup(vault, [LANE_FAIL, timed_out])
    step(driver)
    note = parse_task_note(tasks / "C-01.md")
    assert note.escalations == 0
    assert "rc=124" in (tmp_path / "escalations" / "C-01.md").read_text()


def test_successful_but_unparseable_reply_is_still_a_hard_block(vault):
    _tmp_path, tasks, _runner, _clock, driver = setup(
        vault, [LANE_FAIL, RunResult(returncode=0, stdout="42")]
    )
    step(driver)
    note = parse_task_note(tasks / "C-01.md")
    assert note.blocked_reason == "HARD: Opus decided unparseable"
    assert note.escalations == 1


def test_user_flagging_needs_user_during_backoff_drops_the_retry(vault):
    _tmp_path, tasks, runner, clock, driver = setup(vault, [LANE_FAIL, OPUS_DOWN])
    step(driver)
    path = tasks / "C-01.md"
    path.write_text(path.read_text().replace("tier: 2", "tier: 2\nneeds_user: true"))
    clock.t += ESCALATION_RETRY_BACKOFF_S[0] + 1
    step(driver)
    assert len(opus_calls(runner)) == 1
    assert len(lane_calls(runner)) == 1


def test_status_lists_held_escalation(vault):
    _tmp_path, _tasks, _runner, _clock, driver = setup(vault, [LANE_FAIL, OPUS_DOWN])
    step(driver)
    assert any(
        "C-01" in line and "Opus escalation retry" in line and "1 of 3" in line
        for line in driver.snapshot_lines()
    )


def test_redact_stderr_hides_secrets_and_bounds_length():
    gh_word = "gh" + "p_abcdefghijklmnop1234"
    raw = "line one\n" + "x" * 2000 + "\napi_" + "key: abc123\n" + gh_word + " tail"
    out = redact_stderr(raw)
    assert "abc123" not in out
    assert gh_word not in out
    assert "\n" not in out
    assert len(out) <= 600
    assert out.endswith("tail")
    assert redact_stderr("") == "(empty)"


def test_tier3_lane_command_tells_the_lane_to_pass_tool_opencode():
    cmd = lane_command("C-11", 3)
    assert "--tool opencode" in cmd[cmd.index("--append-system-prompt") + 1]
    assert cmd[-1] == "/forge next ai-agents-compendium C-11"
    for tier in (2, None):
        prompt = lane_command("C-01", tier)[
            lane_command("C-01", tier).index("--append-system-prompt") + 1
        ]
        assert "--tool" not in prompt


def test_launching_a_tier3_task_uses_the_tier3_lane_command(vault):
    tmp_path, tasks, lanes_root = vault
    write_task(tasks, "C-11", tier=3)
    make_lanes(tmp_path, 5)
    runner = FakeRunner()
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    step(driver)
    assert runner.calls[0][0] == lane_command("C-11", 3)
