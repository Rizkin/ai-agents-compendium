"""Routes (spec 4.4): load config/routes.toml, build child envs, probe one route."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

KNOWN_ROUTES = frozenset({"glm", "opencode", "command-code", "astra", "opus", "haiku"})

KEY_TYPES = {
    "name": str,
    "argv": list,
    "model": str,
    "stdin_prompt": bool,
    "tools_off": bool,
    "single_turn": bool,
    "auth_mode": str,
    "env_allow": list,
    "sandbox": str,
    "quota_pattern": str,
    "reset_pattern": str,
    "available": bool,
    "notes": str,
}


class RouteSchemaError(ValueError):
    pass


@dataclass(frozen=True)
class Route:
    name: str
    argv: list[str]
    model: str
    stdin_prompt: bool
    tools_off: bool
    single_turn: bool
    auth_mode: str
    env_allow: list[str]
    sandbox: str
    quota_re: re.Pattern
    reset_re: re.Pattern
    available: bool
    notes: str


BASE_ENV_KEYS = frozenset({"PATH", "HOME", "TERM", "LANG", "USER", "COMPENDIUM_DATA"})
FORBIDDEN_ENV = frozenset({"OPENAI_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY"})
FORBIDDEN_PREFIXES = ("ANTHROPIC_", "ZAI_", "OPENAI_", "OPENROUTER_")


def route_env(route: Route, parent_env) -> dict[str, str]:
    env = {}
    for key, value in parent_env.items():
        if key in FORBIDDEN_ENV or key.startswith(FORBIDDEN_PREFIXES):
            continue
        if key in BASE_ENV_KEYS or key.startswith("XDG_") or key in route.env_allow:
            env[key] = value
    return env


def load_routes(path) -> dict[str, Route]:
    raw = tomllib.loads(Path(path).read_text())
    if not raw:
        raise RouteSchemaError("no routes defined")
    return {key: _parse_route(key, table) for key, table in raw.items()}


def _parse_route(key: str, table: dict) -> Route:
    if key not in KNOWN_ROUTES:
        raise RouteSchemaError(f"unknown route: {key}")
    missing = sorted(set(KEY_TYPES) - set(table))
    if missing:
        raise RouteSchemaError(f"{key}: missing keys: {missing}")
    unknown = sorted(set(table) - set(KEY_TYPES))
    if unknown:
        raise RouteSchemaError(f"{key}: unknown keys: {unknown}")
    if table["name"] != key:
        raise RouteSchemaError(f"{key}: name mismatch: {table['name']!r}")
    for field, kind in KEY_TYPES.items():
        if not isinstance(table[field], kind):
            raise RouteSchemaError(f"{key}: {field} must be {kind.__name__}")
    if not table["argv"] or not all(isinstance(part, str) for part in table["argv"]):
        raise RouteSchemaError(f"{key}: argv must be a non-empty list of strings")
    if not all(isinstance(part, str) for part in table["env_allow"]):
        raise RouteSchemaError(f"{key}: env_allow must be a list of strings")
    try:
        quota_re = re.compile(table["quota_pattern"])
        reset_re = re.compile(table["reset_pattern"])
    except re.error as exc:
        raise RouteSchemaError(f"{key}: bad pattern: {exc}") from exc
    return Route(
        name=key,
        argv=list(table["argv"]),
        model=table["model"],
        stdin_prompt=table["stdin_prompt"],
        tools_off=table["tools_off"],
        single_turn=table["single_turn"],
        auth_mode=table["auth_mode"],
        env_allow=list(table["env_allow"]),
        sandbox=table["sandbox"],
        quota_re=quota_re,
        reset_re=reset_re,
        available=table["available"],
        notes=table["notes"],
    )
