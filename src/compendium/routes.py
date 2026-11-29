"""Routes (spec 4.4): load config/routes.toml, build child envs, probe one route."""

from __future__ import annotations

import contextlib
import json
import os
import re
import signal
import subprocess
import time
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path

from compendium.config import ENV_DATA, data_root
from compendium.lanes import RunResult

KNOWN_ROUTES = frozenset({"glm", "opencode", "astra", "opus", "haiku"})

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
    "prompt_file_flag": str,
}

OPTIONAL_KEYS = frozenset({"prompt_file_flag"})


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
    prompt_file_flag: str = ""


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
    missing = sorted(set(KEY_TYPES) - set(table) - OPTIONAL_KEYS)
    if missing:
        raise RouteSchemaError(f"{key}: missing keys: {missing}")
    unknown = sorted(set(table) - set(KEY_TYPES))
    if unknown:
        raise RouteSchemaError(f"{key}: unknown keys: {unknown}")
    if table["name"] != key:
        raise RouteSchemaError(f"{key}: name mismatch: {table['name']!r}")
    for field, kind in KEY_TYPES.items():
        if field not in table:
            continue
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
        prompt_file_flag=table.get("prompt_file_flag", ""),
    )


PROBE_TIMEOUT_S = 300.0
PROBE_PROMPT = (
    'Reply with exactly one JSON object and no other text: '
    '{"status": "ok", "route": "<route name>"}'
)
PROBE_EXPECTED_KEYS = ("status", "route")


class SubprocessProbeRunner:
    """Route-probe seam: probe CLIs may take the prompt on stdin, lanes never do."""

    def run(self, cmd, cwd, env=None, timeout=None, stdin_text=None) -> RunResult:
        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            stdin=subprocess.PIPE if stdin_text is not None else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        try:
            stdout, stderr = proc.communicate(timeout=timeout, input=stdin_text)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            stdout, stderr = proc.communicate()
            return RunResult(
                returncode=124, stdout=stdout or "", stderr=stderr or "", timed_out=True
            )
        return RunResult(proc.returncode, stdout, stderr)


@dataclass(frozen=True)
class ProbeResult:
    route: str
    returncode: int
    latency_s: float
    json_valid: bool
    quota_hit: bool
    quota_line: str = ""
    reset_hint: str = ""
    auth_ok: bool = False
    env_passed: tuple[str, ...] = ()  # names only, never values
    env_removed: tuple[str, ...] = ()


def probe(route, runner, clock, cwd=None, env=None, prompt=PROBE_PROMPT, timeout=PROBE_TIMEOUT_S):
    _, probe_result = probe_full(
        route, runner, clock, cwd=cwd, env=env, prompt=prompt, timeout=timeout
    )
    return probe_result


def probe_full(route, runner, clock, cwd=None, env=None, prompt=PROBE_PROMPT, timeout=PROBE_TIMEOUT_S):
    parent_env = os.environ if env is None else env
    child_env = route_env(route, parent_env)
    argv = list(route.argv)
    stdin_text = prompt if route.stdin_prompt else None
    if not route.stdin_prompt:
        argv.append(prompt)
    started = clock.now()
    run_result = runner.run(
        argv, cwd if cwd is not None else Path.cwd(), child_env, timeout, stdin_text
    )
    latency = clock.now() - started
    env_passed = tuple(sorted(child_env))
    env_removed = tuple(sorted(set(parent_env) - set(child_env)))
    return run_result, _judge(route, run_result, latency, env_passed, env_removed)


def _judge(route, run_result, latency, env_passed=(), env_removed=()) -> ProbeResult:
    combined = run_result.stdout + "\n" + run_result.stderr
    quota_match = route.quota_re.search(combined)
    quota_line = ""
    if quota_match:
        line_start = combined.rfind("\n", 0, quota_match.start()) + 1
        line_end = combined.find("\n", quota_match.end())
        quota_line = combined[line_start : len(combined) if line_end == -1 else line_end]
    reset_hint = ""
    reset_match = route.reset_re.search(combined)
    if reset_match:
        reset_hint = reset_match.group(1) if reset_match.groups() else reset_match.group(0)
    json_valid = _json_valid(run_result.stdout)
    return ProbeResult(
        route=route.name,
        returncode=run_result.returncode,
        latency_s=latency,
        json_valid=json_valid,
        quota_hit=quota_match is not None,
        quota_line=quota_line,
        reset_hint=reset_hint,
        auth_ok=run_result.returncode == 0 and quota_match is None and not run_result.timed_out,
        env_passed=env_passed,
        env_removed=env_removed,
    )


def _balanced_end(text: str, start: int) -> int:
    """Index of the closing brace matching text[start] ('{'), or -1; brace- and string-aware."""
    depth = 0
    in_str = False
    escape = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
    return -1


def _json_spans(text: str) -> list[tuple[int, int]]:
    """Top-level balanced {...} spans, skipping the inside of earlier spans; an unterminated
    brace (CLI banner junk) only costs itself, not the spans after it."""
    spans = []
    i = 0
    while i < len(text):
        if text[i] == "{":
            end = _balanced_end(text, i)
            if end == -1:
                i += 1
            else:
                spans.append((i, end))
                i = end + 1
        else:
            i += 1
    return spans


def _extract_json_object(text: str) -> dict | None:
    """The last balanced {...} in the reply that parses as a JSON object, or None.
    Route CLIs wrap the JSON in startup banners (headers, permission warnings, box drawing)."""
    for start, end in reversed(_json_spans(text)):
        try:
            parsed = json.loads(text[start : end + 1])
        except ValueError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def _json_valid(stdout: str) -> bool:
    parsed = _extract_json_object(stdout)
    return parsed is not None and all(key in parsed for key in PROBE_EXPECTED_KEYS)


class MonotonicClock:
    def now(self):
        return time.monotonic()


def main(argv=None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="routes")
    sub = parser.add_subparsers(dest="command", required=True)
    probe_parser = sub.add_parser("probe", help="send one synthetic zero-shot JSON job per route")
    probe_parser.add_argument("--config", type=Path, default=Path("config/routes.toml"))
    probe_parser.add_argument("--route", help="probe only this route name")
    probe_parser.add_argument("--prompt-file", type=Path, help="read the probe prompt from a file")
    probe_parser.add_argument(
        "--out", type=Path, help="write raw output and results.json here (default: COMPENDIUM_DATA/routes)"
    )
    args = parser.parse_args(argv)
    routes = load_routes(args.config)
    if args.route:
        if args.route not in routes:
            parser.error(f"unknown route: {args.route}")
        names = [args.route]
    else:
        names = sorted(name for name, route in routes.items() if route.available)
    if args.out:
        out_dir = args.out
    elif os.environ.get(ENV_DATA):
        out_dir = data_root() / "routes"
    else:
        parser.error(f"{ENV_DATA} is not set; set it or pass --out")
    out_dir.mkdir(parents=True, exist_ok=True)
    prompt = args.prompt_file.read_text() if args.prompt_file else PROBE_PROMPT
    runner = SubprocessProbeRunner()
    clock = MonotonicClock()
    records = []
    for name in names:
        run_result, result = probe_full(routes[name], runner, clock, prompt=prompt)
        (out_dir / f"{name}.txt").write_text(run_result.stdout + "\n" + run_result.stderr)
        record = asdict(result)
        records.append(record)
        counts = {key: value for key, value in record.items() if key != "quota_line"}
        print(json.dumps(counts, sort_keys=True))
    (out_dir / "results.json").write_text(json.dumps(records, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
