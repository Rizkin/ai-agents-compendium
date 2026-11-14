from pathlib import Path

import pytest

from compendium.routes import KNOWN_ROUTES, RouteSchemaError, load_routes

REPO_CONFIG = Path(__file__).resolve().parents[1] / "config" / "routes.toml"

VALID_ENTRY = r"""
[glm]
name = "glm"
argv = ["fake-cli", "-p"]
model = "glm-5.3"
stdin_prompt = true
tools_off = false
single_turn = true
auth_mode = "zai-plan"
env_allow = []
sandbox = ""
quota_pattern = "usage limit"
reset_pattern = 'resets?\s+(?:at\s+)?(\d{1,2}:\d{2})'
available = true
notes = "synthetic fixture"
"""


def write_toml(tmp_path, text):
    path = tmp_path / "routes.toml"
    path.write_text(text)
    return path


EXPECTED_ROUTES = {"glm", "opencode", "astra", "opus", "haiku"}


def test_known_routes_are_exactly_the_five_approved():
    assert set(KNOWN_ROUTES) == EXPECTED_ROUTES
    assert "command-code" not in KNOWN_ROUTES


def test_committed_config_loads_the_five_routes_and_drops_command_code():
    routes = load_routes(REPO_CONFIG)
    assert set(routes) == EXPECTED_ROUTES
    assert "command-code" not in routes


def test_committed_routes_have_usable_probe_fields():
    routes = load_routes(REPO_CONFIG)
    for route in routes.values():
        assert route.argv and all(isinstance(part, str) for part in route.argv)
        assert isinstance(route.stdin_prompt, bool)
        assert route.auth_mode
        assert route.quota_re.pattern
        assert route.reset_re.pattern
        assert route.notes


def test_no_route_allowlists_a_banned_credential_name():
    routes = load_routes(REPO_CONFIG)
    banned = {"OPENAI_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY"}
    for route in routes.values():
        assert not banned & set(route.env_allow)


def test_command_code_argv_matches_bin_build_invocation():
    # bin/build's command-code inner command is: cmd -p <prompt> (its --scope is a
    # bin/build wrapper flag, not a CLI flag; the CLI takes the prompt as its argument).
    route = load_routes(REPO_CONFIG)["command-code"]
    assert route.argv == ["bwrap", "--ro-bind", "/", "/", "--", "cmd", "-p"]
    assert route.stdin_prompt is False
    assert route.tools_off is True  # tools withheld by default: no --tools-all flag
    assert route.sandbox == "bubblewrap"


def test_missing_key_fails(tmp_path):
    text = VALID_ENTRY.replace('model = "glm-5.3"\n', "")
    with pytest.raises(RouteSchemaError, match="missing keys"):
        load_routes(write_toml(tmp_path, text))


def test_wrong_type_fails(tmp_path):
    text = VALID_ENTRY.replace('argv = ["fake-cli", "-p"]', 'argv = "fake-cli -p"')
    with pytest.raises(RouteSchemaError, match="argv"):
        load_routes(write_toml(tmp_path, text))


def test_unknown_route_fails(tmp_path):
    with pytest.raises(RouteSchemaError, match="unknown route"):
        load_routes(write_toml(tmp_path, VALID_ENTRY.replace("[glm]", "[bogus]")))


def test_name_mismatch_fails(tmp_path):
    text = VALID_ENTRY.replace('name = "glm"', 'name = "other"')
    with pytest.raises(RouteSchemaError, match="name mismatch"):
        load_routes(write_toml(tmp_path, text))


def test_unknown_key_fails(tmp_path):
    text = VALID_ENTRY.replace('notes = "synthetic fixture"', 'notes = "x"\napi_key = "y"')
    with pytest.raises(RouteSchemaError, match="unknown keys"):
        load_routes(write_toml(tmp_path, text))


def test_bad_regex_fails(tmp_path):
    text = VALID_ENTRY.replace('quota_pattern = "usage limit"', 'quota_pattern = "usage(limit"')
    with pytest.raises(RouteSchemaError, match="bad pattern"):
        load_routes(write_toml(tmp_path, text))


def test_empty_file_fails(tmp_path):
    with pytest.raises(RouteSchemaError, match="no routes"):
        load_routes(write_toml(tmp_path, ""))
