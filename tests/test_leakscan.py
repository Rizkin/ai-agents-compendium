import hashlib
import json
import subprocess
import sys
from io import StringIO

import pytest

from compendium.leakscan import main


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    run = subprocess.run(
        ["git", "init", "-q", "-b", "main", "."], capture_output=True, check=False
    )
    assert run.returncode == 0
    subprocess.run(
        ["git", "config", "user.email", "t@example.com"],
        capture_output=True,
        check=False,
    )
    subprocess.run(["git", "config", "user.name", "t"], capture_output=True, check=False)
    commit_file(tmp_path, "README.md", "clean baseline\n")
    return tmp_path


@pytest.fixture
def clone(tmp_path):
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    work = tmp_path / "work"
    subprocess.run(
        ["git", "clone", "-q", str(bare), str(work)], capture_output=True, check=True
    )
    subprocess.run(
        ["git", "symbolic-ref", "HEAD", "refs/heads/main"],
        cwd=work,
        capture_output=True,
        check=True,
    )
    subprocess.run(
        ["git", "config", "user.email", "t@example.com"],
        cwd=work,
        capture_output=True,
        check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "t"], cwd=work, capture_output=True, check=True
    )
    return work


def git(repo, *args):
    out = subprocess.run(
        ["git", *args], capture_output=True, text=True, cwd=repo, check=False
    )
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


def commit_file(repo, name, content):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", f"add {name}")
    return git(repo, "rev-parse", "HEAD")


def write_denylist(root, payload):
    path = root / "leakscan" / "denylist.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload))


def write_json(root, name, payload):
    path = root / "leakscan" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload))


SECRET = "ANTHROPIC_" + "API_KEY=" + "sk-" + "ant-probably-real-key-" + "0123456789abcdef"

ALNUM = "abcdefghijklmnopqrstuvwxyz0123456789"


def runtime_key(head: str, length: int) -> str:
    return head + (ALNUM * 4)[:length]

SHINGLE_SENTENCE = (
    "synthetic fixture sentence with exactly twelve plain english words inside it now"
)


def run_hook(work, payload, monkeypatch):
    monkeypatch.setattr(sys, "stdin", StringIO(payload))
    return main(["hook", "--repo", str(work), "--remote", "origin"])


def remote_sha(work, branch="main"):
    out = subprocess.run(
        ["git", "rev-parse", "--verify", f"refs/remotes/origin/{branch}"],
        capture_output=True,
        text=True,
        cwd=work,
        check=False,
    )
    return out.stdout.strip() if out.returncode == 0 else "0" * 40


def push_line(work, ref="refs/heads/main", branch="main"):
    local = git(work, "rev-parse", ref if "/" in ref else f"refs/heads/{ref}")
    return f"{ref} {local} refs/heads/{branch} {remote_sha(work, branch)}\n"


def test_clean_repo_passes(repo):
    head = commit_file(repo, "src/thing.py", "x = 1\n")
    assert main(["check", "--base", git(repo, "rev-parse", "HEAD~1"), "--head", head]) == 0


def test_pdf_under_data_dir_is_blocked(repo):
    head = commit_file(repo, "vendor/compendium-data/sources/book.pdf", "%PDF-1.4 fake")
    assert main(["check", "--base", git(repo, "rev-parse", "HEAD~1"), "--head", head]) == 1


def test_shingle_from_denylist_is_blocked(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    write_denylist(tmp_path / "data", {"hashes": [], "shingles": [SHINGLE_SENTENCE]})
    head = commit_file(repo, "chapter.md", f"intro line\n{SHINGLE_SENTENCE}\ntail\n")
    assert main(["check", "--base", git(repo, "rev-parse", "HEAD~1"), "--head", head]) == 1


def test_shingle_normalization_matches_case_and_punctuation(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    write_denylist(tmp_path / "data", {"hashes": [], "shingles": [SHINGLE_SENTENCE]})
    noised = "Intro line. " + SHINGLE_SENTENCE.upper().replace(" ", ",  ") + " Tail."
    head = commit_file(repo, "chapter.md", noised)
    assert main(["check", "--base", git(repo, "rev-parse", "HEAD~1"), "--head", head]) == 1


def test_hash_from_denylist_is_blocked(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    blob = "leaked prose body\n"
    digest = hashlib.sha256(blob.encode()).hexdigest()
    write_denylist(tmp_path / "data", {"hashes": [digest], "shingles": []})
    head = commit_file(repo, "dump.txt", blob)
    assert main(["check", "--base", git(repo, "rev-parse", "HEAD~1"), "--head", head]) == 1


def test_secret_is_blocked(repo):
    head = commit_file(repo, "ci.env", SECRET + "\n")
    assert main(["check", "--base", git(repo, "rev-parse", "HEAD~1"), "--head", head]) == 1


@pytest.mark.parametrize(
    "head,length",
    [
        ("sk-" + "ant-", 24),
        ("sk-" + "proj-", 24),
        ("sk-" + "or-" + "v1-", 24),
        ("sk-", 32),
    ],
    ids=["ant", "proj", "or-v1", "generic"],
)
def test_bare_secret_key_shapes_are_blocked(repo, head, length):
    key = runtime_key(head, length)
    tip = commit_file(repo, "ci.env", key + "\n")
    assert main(["check", "--base", git(repo, "rev-parse", "HEAD~1"), "--head", tip]) == 1


def test_plain_words_starting_with_sk_are_allowed(repo):
    tip = commit_file(repo, "req.txt", "pip install sk-learn\nlabel = sk-1\n")
    assert main(["check", "--base", git(repo, "rev-parse", "HEAD~1"), "--head", tip]) == 0


def test_missing_denylist_still_applies_path_and_secret_rules(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    head = commit_file(repo, "compendium-data/web/page.html", "<html>cached</html>")
    assert main(["check", "--base", git(repo, "rev-parse", "HEAD~1"), "--head", head]) == 1


def test_hook_scans_every_pushed_ref(repo, monkeypatch):
    base = git(repo, "rev-parse", "HEAD")
    clean = commit_file(repo, "clean.txt", "fine\n")
    git(repo, "checkout", "-q", "-b", "feat")
    secret = commit_file(repo, "ci.env", SECRET + "\n")
    payload = (
        f"{base} {clean} refs/heads/main {base}\n"
        f"{base} {secret} refs/heads/feat {base}\n"
    )
    assert run_hook(repo, payload, monkeypatch) == 1


def test_hook_skips_ref_deletions(repo, monkeypatch):
    head = git(repo, "rev-parse", "HEAD")
    payload = f"refs/heads/gone {'0' * 40} refs/heads/gone {head}\n"
    assert run_hook(repo, payload, monkeypatch) == 0


def test_hook_clean_push_passes(clone, monkeypatch):
    commit_file(clone, "src/thing.py", "x = 1\n")
    assert run_hook(clone, push_line(clone), monkeypatch) == 0


def test_hook_first_push_of_everything_is_scanned(clone, monkeypatch):
    commit_file(clone, "ci.env", SECRET + "\n")
    assert run_hook(clone, push_line(clone), monkeypatch) == 1


def test_hook_blocks_secret_added_then_removed_in_intermediate_commit(clone, monkeypatch):
    commit_file(clone, "README.md", "clean baseline\n")
    git(clone, "push", "-q", "origin", "main")
    git(clone, "fetch", "-q", "origin")
    assert remote_sha(clone) != "0" * 40
    commit_file(clone, "ci.env", SECRET + "\n")
    git(clone, "rm", "-q", "ci.env")
    git(clone, "commit", "-q", "-m", "remove ci.env")
    assert run_hook(clone, push_line(clone), monkeypatch) == 1


def test_hook_blocks_secret_in_merge_conflict_resolution(clone, monkeypatch):
    commit_file(clone, "shared.txt", "one\n")
    git(clone, "push", "-q", "origin", "main")
    git(clone, "fetch", "-q", "origin")
    git(clone, "checkout", "-q", "-b", "side")
    commit_file(clone, "shared.txt", "side edit\n")
    git(clone, "checkout", "-q", "main")
    commit_file(clone, "shared.txt", "main edit\n")
    merged = subprocess.run(
        ["git", "merge", "side"], cwd=clone, capture_output=True, text=True, check=False
    )
    assert merged.returncode != 0
    (clone / "shared.txt").write_text("resolved\n" + SECRET + "\n")
    git(clone, "add", "-A")
    git(clone, "commit", "-q", "-m", "merge side")
    assert run_hook(clone, push_line(clone), monkeypatch) == 1


def test_hook_blocks_secret_only_on_second_ref(clone, monkeypatch):
    commit_file(clone, "clean.txt", "fine\n")
    git(clone, "push", "-q", "origin", "main")
    git(clone, "fetch", "-q", "origin")
    git(clone, "checkout", "-q", "-b", "feat")
    commit_file(clone, "ci.env", SECRET + "\n")
    payload = push_line(clone, ref="refs/heads/main") + push_line(
        clone, ref="refs/heads/feat", branch="feat"
    )
    assert run_hook(clone, payload, monkeypatch) == 1


def test_hook_new_branch_without_origin_head_or_local_main_passes(clone, monkeypatch):
    commit_file(clone, "docs/notes.md", "plain notes\n")
    git(clone, "checkout", "-q", "-b", "feature")
    payload = (
        f"refs/heads/feature {git(clone, 'rev-parse', 'HEAD')} "
        f"refs/heads/feature {'0' * 40}\n"
    )
    assert run_hook(clone, payload, monkeypatch) == 0


def test_secret_in_intermediate_commit_is_blocked(repo):
    commit_file(repo, "ci.env", SECRET + "\n")
    git(repo, "rm", "-q", "ci.env")
    git(repo, "commit", "-q", "-m", "remove ci.env")
    base = git(repo, "rev-parse", "HEAD~2")
    assert main(["check", "--base", base, "--head", "HEAD"]) == 1


def test_data_root_allow_hash_skips_content_checks(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    digest = hashlib.sha256((SECRET + "\n").encode()).hexdigest()
    write_json(tmp_path / "data", "allow-hashes.json", {"allow_hashes": [digest]})
    head = commit_file(repo, "ci.env", SECRET + "\n")
    assert main(["check", "--base", git(repo, "rev-parse", "HEAD~1"), "--head", head]) == 0


def test_repo_local_allowlist_file_has_no_effect(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    digest = hashlib.sha256((SECRET + "\n").encode()).hexdigest()
    (repo / "leakscan-allow.json").write_text(json.dumps({"allow_hashes": [digest]}))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "add repo-local allowlist")
    head = commit_file(repo, "ci.env", SECRET + "\n")
    assert main(["check", "--base", git(repo, "rev-parse", "HEAD~1"), "--head", head]) == 1


def test_install_writes_executable_pre_push_hook(repo):
    assert main(["install", "--repo", str(repo)]) == 0
    hook = repo / ".git" / "hooks" / "pre-push"
    assert hook.exists()
    assert hook.stat().st_mode & 0o111
    assert "leakscan" in hook.read_text()
