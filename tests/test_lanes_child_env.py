from compendium.lanes import ENV_ALLOWLIST, RunResult
from conftest import write_task
from fakes import FakeClock, FakeRunner, make_driver
from test_lanes_driver import make_lanes

FAKE = "FAKE_KEY_123"


def _planted_secrets(monkeypatch):
    for name in (
        "OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "ZAI_API_KEY",
        "MY_SERVICE_TOKEN",
        "VAULT_SECRET",
    ):
        monkeypatch.setenv(name, FAKE)
    monkeypatch.setenv("XDG_CONFIG_HOME", "/xdg-test")
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Rizwan Moidunni")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "riz@example.invalid")
    monkeypatch.setenv("UNRELATED_VAR", "keep-out")


def test_child_env_excludes_planted_secrets(vault, monkeypatch):
    tmp_path, tasks, lanes_root = vault
    _planted_secrets(monkeypatch)
    driver = make_driver(tmp_path, tasks, lanes_root, FakeRunner(), FakeClock())
    env = driver.child_env()
    assert FAKE not in env.values()
    assert not any(
        name in env
        for name in (
            "OPENAI_API_KEY",
            "OPENROUTER_API_KEY",
            "ANTHROPIC_API_KEY",
            "ANTHROPIC_AUTH_TOKEN",
            "ZAI_API_KEY",
            "MY_SERVICE_TOKEN",
            "VAULT_SECRET",
            "UNRELATED_VAR",
        )
    )


def test_child_env_keeps_allowlisted_vars(vault, monkeypatch):
    tmp_path, tasks, lanes_root = vault
    _planted_secrets(monkeypatch)
    driver = make_driver(tmp_path, tasks, lanes_root, FakeRunner(), FakeClock(), nvm_bin="/opt/nvm/bin")
    env = driver.child_env()
    assert env["PATH"].startswith("/opt/nvm/bin:")
    assert env["XDG_CONFIG_HOME"] == "/xdg-test"
    assert env["GIT_AUTHOR_NAME"] == "Rizwan Moidunni"
    assert env["COMPENDIUM_DATA"]


def test_escalation_runner_receives_child_env(vault, monkeypatch):
    tmp_path, tasks, lanes_root = vault
    _planted_secrets(monkeypatch)
    write_task(tasks, "C-01", tier=2)
    make_lanes(tmp_path, 5)
    runner = FakeRunner(
        results=[RunResult(returncode=1), RunResult(stdout="retry")]
    )
    driver = make_driver(tmp_path, tasks, lanes_root, runner, FakeClock())
    driver.tick()
    driver.drain()
    for call in runner.calls:
        assert FAKE not in call[2].values()


def test_child_env_strips_provider_prefixed_vars_even_if_allowlisted(vault, monkeypatch):
    tmp_path, tasks, lanes_root = vault
    for name in ("OPENAI_BASE_URL", "OPENROUTER_SITE_URL", "ANTHROPIC_MODEL", "ZAI_PLAN"):
        monkeypatch.setenv(name, FAKE)
    monkeypatch.setattr(
        "compendium.lanes.ENV_ALLOWLIST", (*ENV_ALLOWLIST, "OPENAI_BASE_URL")
    )
    driver = make_driver(tmp_path, tasks, lanes_root, FakeRunner(), FakeClock())
    env = driver.child_env()
    assert FAKE not in env.values()
    for name in ("OPENAI_BASE_URL", "OPENROUTER_SITE_URL", "ANTHROPIC_MODEL", "ZAI_PLAN"):
        assert name not in env
