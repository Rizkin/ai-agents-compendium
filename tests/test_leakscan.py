import hashlib
import json
import subprocess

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


SHINGLE_SENTENCE = (
    "synthetic fixture sentence with exactly twelve plain english words inside it now"
)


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
    key = "sk-" + "ant-probably-real-key-" + "0123456789abcdef"
    head = commit_file(repo, "ci.env", "ANTHROPIC_" + "API_KEY=" + key + "\n")
    assert main(["check", "--base", git(repo, "rev-parse", "HEAD~1"), "--head", head]) == 1


def test_missing_denylist_still_applies_path_and_secret_rules(repo, monkeypatch, tmp_path):
    monkeypatch.setenv("COMPENDIUM_DATA", str(tmp_path / "data"))
    head = commit_file(repo, "compendium-data/web/page.html", "<html>cached</html>")
    assert main(["check", "--base", git(repo, "rev-parse", "HEAD~1"), "--head", head]) == 1


def test_hook_scans_every_pushed_ref(repo, monkeypatch):
    import sys
    from io import StringIO

    base = git(repo, "rev-parse", "HEAD")
    clean = commit_file(repo, "clean.txt", "fine\n")
    git(repo, "checkout", "-q", "-b", "feat")
    key = "sk-" + "ant-probably-real-key-" + "0123456789abcdef"
    secret = commit_file(repo, "ci.env", "ANTHROPIC_" + "API_KEY=" + key + "\n")
    payload = (
        f"{base} {clean} refs/heads/main {base}\n"
        f"{base} {secret} refs/heads/feat {base}\n"
    )
    monkeypatch.setattr(sys, "stdin", StringIO(payload))
    assert main(["hook", "--repo", str(repo)]) == 1


def test_secret_in_intermediate_commit_is_blocked(repo):
    key = "sk-" + "ant-probably-real-key-" + "0123456789abcdef"
    commit_file(repo, "ci.env", "ANTHROPIC_" + "API_KEY=" + key + "\n")
    git(repo, "rm", "-q", "ci.env")
    git(repo, "commit", "-q", "-m", "remove ci.env")
    base = git(repo, "rev-parse", "HEAD~2")
    assert main(["check", "--base", base, "--head", "HEAD"]) == 1


def test_allowlisted_synthetic_blob_passes_secret_scan(repo):
    key = "sk-" + "ant-probably-real-key-" + "0123456789abcdef"
    content = "ANTHROPIC_" + "API_KEY=" + key + "\n"
    digest = hashlib.sha256(content.encode()).hexdigest()
    (repo / "leakscan-allow.json").write_text(json.dumps({"allow_hashes": [digest]}))
    head = commit_file(repo, "ci.env", content)
    assert main(["check", "--base", git(repo, "rev-parse", "HEAD~1"), "--head", head]) == 0


def test_hook_new_branch_without_origin_head_falls_back(repo, monkeypatch):
    import sys
    from io import StringIO

    head = commit_file(repo, "docs/notes.md", "plain notes\n")
    payload = f"{'0' * 40} {head} refs/heads/feature {'0' * 40}\n"
    monkeypatch.setattr(sys, "stdin", StringIO(payload))
    assert main(["hook", "--repo", str(repo)]) == 0


def test_install_writes_executable_pre_push_hook(repo):
    assert main(["install", "--repo", str(repo)]) == 0
    hook = repo / ".git" / "hooks" / "pre-push"
    assert hook.exists()
    assert hook.stat().st_mode & 0o111
    assert "leakscan" in hook.read_text()
