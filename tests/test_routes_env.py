from dataclasses import replace

from compendium.routes import load_routes, route_env
from test_routes_schema import VALID_ENTRY, write_toml

SENTINEL = "FAKE_KEY_123"
BANNED = (
    "OPENAI_API_KEY",
    "OPENROUTER_API_KEY",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ZAI_API_KEY",
    "OPENAI_BASE_URL",
    "OPENROUTER_SITE_URL",
    "ANTHROPIC_MODEL",
)


def make_route(tmp_path, **overrides):
    path = write_toml(tmp_path, VALID_ENTRY)
    route = load_routes(path)["glm"]
    return replace(route, **overrides) if overrides else route


def parent_env():
    env = {"PATH": "/bin", "HOME": "/home/x", "COMPENDIUM_DATA": "/data",
           "XDG_CONFIG_HOME": "/xdg"}
    env.update({name: SENTINEL for name in BANNED})
    env["MY_SERVICE_TOKEN"] = SENTINEL
    env["VAULT_SECRET"] = SENTINEL
    env["UNRELATED_VAR"] = "keep-out"
    return env


def test_banned_and_provider_prefixed_keys_never_pass(tmp_path):
    env = route_env(make_route(tmp_path), parent_env())
    assert not any(name in env for name in BANNED)
    assert SENTINEL not in env.values()


def test_base_and_xdg_vars_pass(tmp_path):
    env = route_env(make_route(tmp_path), parent_env())
    assert env["PATH"] == "/bin"
    assert env["HOME"] == "/home/x"
    assert env["COMPENDIUM_DATA"] == "/data"
    assert env["XDG_CONFIG_HOME"] == "/xdg"


def test_unmapped_secret_suffix_stripped_unrelated_dropped(tmp_path):
    env = route_env(make_route(tmp_path), parent_env())
    assert "MY_SERVICE_TOKEN" not in env
    assert "VAULT_SECRET" not in env
    assert "UNRELATED_VAR" not in env


def test_explicitly_mapped_credential_passes(tmp_path):
    route = make_route(tmp_path, env_allow=["MY_SERVICE_TOKEN"])
    env = route_env(route, parent_env())
    assert env["MY_SERVICE_TOKEN"] == SENTINEL
    assert "VAULT_SECRET" not in env


def test_mapped_banned_name_is_still_stripped(tmp_path):
    route = make_route(tmp_path, env_allow=["ZAI_API_KEY", "OPENAI_API_KEY"])
    env = route_env(route, parent_env())
    assert "ZAI_API_KEY" not in env
    assert "OPENAI_API_KEY" not in env
