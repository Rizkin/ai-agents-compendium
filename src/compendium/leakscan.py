"""V0 leak scan: blocks a push whose diff carries source/web text or secrets.

Checks, in order, for every added/modified file in the diff:
  1. path rule    — file sits under a data-dir pattern (denylist or defaults)
  2. blob hash    — sha256 matches a denylisted hash
  3. shingle      — any normalized 12-word shingle matches a denylisted shingle
  4. secrets      — known credential/key shapes appear in the text

The denylist lives at <COMPENDIUM_DATA>/leakscan/denylist.json and is never
stored in git. A missing denylist disables checks 2-3; the path and secret
rules always apply. Synthetic-fixture blobs that predate this rule and cannot
be rewritten out of history are allowlisted by blob sha256 in
<repo>/leakscan-allow.json (hashes only, never content).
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
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]

HOOK_MARKER = "compendium-leakscan"
ALLOWLIST_FILE = "leakscan-allow.json"
HOOK_TEMPLATE = f"""#!/bin/sh
# {HOOK_MARKER}: V0 leak scan at push time (installed by `leakscan install`).
exec uv run leakscan hook --repo "$PWD"
"""


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    )
    return out.stdout.strip()


def _empty_tree(repo: Path) -> str:
    return _git(repo, "hash-object", "-w", "-t", "tree", "/dev/null") or (
        "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
    )


def _load_denylist() -> dict:
    path = data_root() / "leakscan" / "denylist.json"
    try:
        payload = json.loads(path.read_text())
    except (OSError, ValueError):
        return {"path_patterns": [], "hashes": [], "shingles": set()}
    return {
        "path_patterns": payload.get("path_patterns", []),
        "hashes": set(payload.get("hashes", [])),
        "shingles": set(payload.get("shingles", [])),
    }


def _load_allowlist(repo: Path) -> set[str]:
    try:
        payload = json.loads((repo / ALLOWLIST_FILE).read_text())
    except (OSError, ValueError):
        return set()
    return set(payload.get("allow_hashes", []))


def _commits(repo: Path, base: str, head: str) -> list[str]:
    out = _git(repo, "rev-list", f"{base}..{head}")
    return [line for line in out.splitlines() if line]


def _changed_files(repo: Path, commit: str) -> list[str]:
    out = _git(
        repo,
        "diff-tree",
        "--root",
        "--no-commit-id",
        "-r",
        "--name-only",
        "--diff-filter=AM",
        commit,
    )
    return [line for line in out.splitlines() if line]


def _blob(repo: Path, ref: str, path: str) -> bytes:
    return subprocess.run(
        ["git", "cat-file", "blob", f"{ref}:{path}"],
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


def scan_diff(repo: Path, base: str, head: str) -> list[str]:
    denylist = _load_denylist()
    allow_hashes = _load_allowlist(repo)
    patterns = DEFAULT_PATH_PATTERNS + denylist["path_patterns"]
    violations = []
    for commit in _commits(repo, base, head):
        for path in _changed_files(repo, commit):
            violations.extend(
                _scan_path(repo, commit, path, patterns, denylist, allow_hashes)
            )
    return list(dict.fromkeys(violations))


def _scan_path(
    repo: Path,
    ref: str,
    path: str,
    patterns: list[str],
    denylist: dict,
    allow_hashes: set[str],
) -> list[str]:
    if _path_violation(path, patterns):
        return [f"path rule: {path}"]
    blob = _blob(repo, ref, path)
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


def _resolve_base(repo: Path, remote_sha: str, local_sha: str) -> str:
    if set(remote_sha) != {"0"}:
        return remote_sha
    out = subprocess.run(
        ["git", "symbolic-ref", "-q", "refs/remotes/origin/HEAD"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    default = out.stdout.strip().replace("refs/remotes/", "") if out.returncode == 0 else ""
    candidates = [default, "main"]
    for ref in candidates:
        if not ref:
            continue
        out = subprocess.run(
            ["git", "merge-base", local_sha, ref],
            cwd=repo,
            capture_output=True,
            text=True,
            check=False,
        )
        if out.returncode == 0:
            return out.stdout.strip()
    return _empty_tree(repo)


def cmd_check(repo: Path, base: str, head: str) -> int:
    violations = scan_diff(repo, base, head)
    for v in violations:
        print(f"V0 BLOCKED: {v}", file=sys.stderr)
    if violations:
        print("push blocked: leak scan found violations", file=sys.stderr)
        return 1
    return 0


def cmd_hook(repo: Path) -> int:
    status = 0
    for line in sys.stdin:
        parts = line.split()
        if len(parts) < 4:
            continue
        _local_ref, local_sha, _remote_ref, remote_sha = parts[:4]
        if set(local_sha) == {"0"}:
            continue
        if cmd_check(repo, _resolve_base(repo, remote_sha, local_sha), local_sha):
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

    p_install = sub.add_parser("install")
    p_install.add_argument("--repo", default=".")

    args = parser.parse_args(argv)
    repo = Path(args.repo).resolve()
    if args.command == "check":
        return cmd_check(repo, args.base, args.head)
    if args.command == "hook":
        return cmd_hook(repo)
    return cmd_install(repo)


if __name__ == "__main__":
    raise SystemExit(main())
