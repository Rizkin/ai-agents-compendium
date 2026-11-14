"""V0 leak scan: blocks a push whose objects carry source/web text or secrets.

For every ref a push updates, the hook enumerates exactly the objects the
remote lacks — `git rev-list --objects <local_sha> --not --remotes=<remote>`
— and checks each blob, in order:
  1. path rule    — blob path sits under a data-dir pattern (denylist or defaults)
  2. blob hash    — sha256 matches a denylisted hash
  3. shingle      — any normalized 12-word shingle matches a denylisted shingle
  4. secrets      — known credential/key shapes appear in the text

The denylist lives at <COMPENDIUM_DATA>/leakscan/denylist.json and is never
stored in git. A missing denylist disables checks 2-3; the path and secret
rules always apply. Synthetic-fixture blobs that cannot be rewritten out of
history are allowlisted by blob sha256 in
<COMPENDIUM_DATA>/leakscan/allow-hashes.json (hashes only, never content).
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

from compendium.config import data_root

SHINGLE_WORDS = 12

DEFAULT_PATH_PATTERNS = [
    "*compendium-data*",
    "*.pdf",
    "*.epub",
    "*.mobi",
    "*.azw3",
    "*.djvu",
]

SECRET_PATTERNS = [
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"(?i)\b(anthropic|openai|openrouter)_api_key\s*[=:]\s*\S+"),
    re.compile(r"\bZAI_API_TOKEN\s*[=:]\s*\S+"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bxox[abps]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bsk-proj-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bsk-or-v1-[A-Za-z0-9]{20,}"),
    re.compile(r"\bsk-[A-Za-z0-9]{32,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]

HOOK_MARKER = "compendium-leakscan"
HOOK_TEMPLATE = f"""#!/bin/sh
# {HOOK_MARKER}: V0 leak scan at push time (installed by `leakscan install`).
exec uv run leakscan hook --repo "$PWD" --remote "$1"
"""


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    )
    return out.stdout.strip()


def _load_denylist() -> dict:
    path = data_root() / "leakscan" / "denylist.json"
    try:
        payload = json.loads(path.read_text())
    except (OSError, ValueError):
        return {"path_patterns": [], "hashes": set(), "shingles": set()}
    return {
        "path_patterns": payload.get("path_patterns", []),
        "hashes": set(payload.get("hashes", [])),
        "shingles": set(payload.get("shingles", [])),
    }


def _load_allow_hashes() -> set[str]:
    path = data_root() / "leakscan" / "allow-hashes.json"
    try:
        payload = json.loads(path.read_text())
    except (OSError, ValueError):
        return set()
    return set(payload.get("allow_hashes", []))


def _objects(repo: Path, head: str, exclude: list[str]) -> list[tuple[str, str]]:
    out = _git(repo, "rev-list", "--objects", head, "--not", *exclude)
    entries = []
    for line in out.splitlines():
        if not line:
            continue
        sha, _, path = line.partition(" ")
        entries.append((sha, path))
    return entries


def _object_type(repo: Path, sha: str) -> str:
    return _git(repo, "cat-file", "-t", sha)


def _blob(repo: Path, sha: str) -> bytes:
    return subprocess.run(
        ["git", "cat-file", "blob", sha],
        cwd=repo,
        capture_output=True,
        check=True,
    ).stdout


def _path_violation(path: str, patterns: list[str]) -> bool:
    name = Path(path).name
    parts = Path(path).parts
    for pattern in patterns:
        if fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(name, pattern):
            return True
    return any(part == "compendium-data" for part in parts)


def _normalize(text: str) -> list[str]:
    return [w for w in re.split(r"[^a-z0-9]+", text.lower()) if w]


def _shingles(words: list[str]) -> set[str]:
    if len(words) < SHINGLE_WORDS:
        return set()
    return {
        " ".join(words[i : i + SHINGLE_WORDS])
        for i in range(len(words) - SHINGLE_WORDS + 1)
    }


def scan_objects(repo: Path, head: str, exclude: list[str]) -> list[str]:
    denylist = _load_denylist()
    allow_hashes = _load_allow_hashes()
    patterns = DEFAULT_PATH_PATTERNS + denylist["path_patterns"]
    violations = []
    for sha, path in _objects(repo, head, exclude):
        if _object_type(repo, sha) != "blob":
            continue
        violations.extend(_scan_blob(repo, sha, path, patterns, denylist, allow_hashes))
    return list(dict.fromkeys(violations))


def _scan_blob(
    repo: Path,
    sha: str,
    path: str,
    patterns: list[str],
    denylist: dict,
    allow_hashes: set[str],
) -> list[str]:
    if path and _path_violation(path, patterns):
        return [f"path rule: {path}"]
    blob = _blob(repo, sha)
    digest = hashlib.sha256(blob).hexdigest()
    if digest in allow_hashes:
        return []
    if blob and digest in denylist["hashes"]:
        return [f"denylisted hash: {path}"]
    try:
        text = blob.decode()
    except UnicodeDecodeError:
        return []
    if denylist["shingles"] & _shingles(_normalize(text)):
        return [f"12-word shingle match: {path}"]
    for pattern in SECRET_PATTERNS:
        if pattern.search(text):
            return [f"secret pattern: {path}"]
    return []


def cmd_check_objects(repo: Path, head: str, exclude: list[str]) -> int:
    violations = scan_objects(repo, head, exclude)
    for v in violations:
        print(f"V0 BLOCKED: {v}", file=sys.stderr)
    if violations:
        print("push blocked: leak scan found violations", file=sys.stderr)
        return 1
    return 0


def cmd_check(repo: Path, base: str, head: str) -> int:
    return cmd_check_objects(repo, head, [base])


def cmd_hook(repo: Path, remote: str) -> int:
    status = 0
    for line in sys.stdin:
        parts = line.split()
        if len(parts) < 4:
            continue
        _local_ref, local_sha, _remote_ref, _remote_sha = parts[:4]
        if set(local_sha) == {"0"}:
            continue
        if cmd_check_objects(repo, local_sha, [f"--remotes={remote}"]):
            status = 1
    return status


def cmd_install(repo: Path) -> int:
    hook_dir = repo / ".git" / "hooks"
    hook_dir.mkdir(parents=True, exist_ok=True)
    hook = hook_dir / "pre-push"
    if hook.exists() and HOOK_MARKER not in hook.read_text():
        print(f"refusing to overwrite foreign hook: {hook}", file=sys.stderr)
        return 1
    hook.write_text(HOOK_TEMPLATE)
    hook.chmod(0o755)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="leakscan")
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check")
    p_check.add_argument("--repo", default=".")
    p_check.add_argument("--base", required=True)
    p_check.add_argument("--head", required=True)

    p_hook = sub.add_parser("hook")
    p_hook.add_argument("--repo", default=".")
    p_hook.add_argument("--remote", default="origin")

    p_install = sub.add_parser("install")
    p_install.add_argument("--repo", default=".")

    args = parser.parse_args(argv)
    repo = Path(args.repo).resolve()
    if args.command == "check":
        return cmd_check(repo, args.base, args.head)
    if args.command == "hook":
        return cmd_hook(repo, args.remote)
    return cmd_install(repo)


if __name__ == "__main__":
    raise SystemExit(main())
