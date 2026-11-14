import json
import subprocess
from pathlib import Path
from urllib.parse import urlparse

from recon_site_server import FixtureServer

REPO_ROOT = Path(__file__).resolve().parent.parent
RECON = REPO_ROOT / "tools" / "recon"

TOOL = ["sh", str(RECON)] if not RECON.stat().st_mode & 0o111 else [str(RECON)]


def run_recon(*args):
    return subprocess.run(
        TOOL + ["run", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def write_seeds(data_root, rows):
    path = data_root / "seeds" / "recon-spike.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("id,url\n" + "".join(f"{sid},{url}\n" for sid, url in rows))
    return path


def test_recon_cli_against_synthetic_fixture_site(tmp_path, data_root):
    with FixtureServer() as server:
        seeds = write_seeds(data_root, [("W99", server.url("/index.html"))])
        out = data_root / "recon" / "run-1"
        proc = run_recon(
            "--seeds", str(seeds), "--out", str(out), "--rate", "0"
        )
        assert proc.returncode == 0, proc.stderr
        report = json.loads((out / "report.json").read_text())
        requests = list(server.requests)

    seed = report["seeds"][0]
    assert seed["id"] == "W99"
    counts = seed["counts"]
    assert counts["in_scope"] == 7
    assert counts["fetched"] == 6
    assert counts["disallowed"] == 1
    assert counts["login_only"] == 1
    assert counts["js_only"] == 1
    assert counts["duplicates"] == 8
    assert counts["out_of_scope"] == 1
    assert counts["redirect_chains"] == 1
    assert counts["redirect_hops"] == 2
    assert counts["triage_units"] == 1

    assert len(seed["redirects"]) == 1
    redirect = seed["redirects"][0]
    assert redirect["hops"] == 2
    assert urlparse(redirect["from"]).path == "/redirect-start"
    assert urlparse(redirect["to"]).path == "/redirect-target.html"

    assert "in_scope=7" in proc.stdout
    assert "fetched=6" in proc.stdout
    assert "seeds=1" in proc.stdout

    assert requests
    assert all(r["method"] == "GET" for r in requests)
    assert not any("authorization" in r["headers"] for r in requests)
    assert not any(r["path"] == "/login" for r in requests)
    assert not any(r["path"] == "/private/secret.html" for r in requests)
    assert sum(r["path"] == "/login-only.html" for r in requests) == 1


def test_recon_cli_refuses_outside_data_root(tmp_path, data_root):
    seeds = write_seeds(data_root, [("W99", "http://127.0.0.1:9/index.html")])
    proc = run_recon(
        "--seeds", str(seeds), "--out", str(tmp_path / "outside"), "--rate", "0"
    )
    assert proc.returncode == 2
    assert "COMPENDIUM_DATA" in proc.stderr
    assert not (tmp_path / "outside").exists()


def test_recon_cli_refuses_seeds_outside_data_root(tmp_path, data_root):
    outside = tmp_path / "seeds.csv"
    outside.write_text("id,url\nW99,http://127.0.0.1:9/\n")
    proc = run_recon(
        "--seeds", str(outside), "--out", str(data_root / "recon" / "x"), "--rate", "0"
    )
    assert proc.returncode == 2
    assert "COMPENDIUM_DATA" in proc.stderr


def test_recon_cli_counts_unreachable_seed_without_raising(tmp_path, data_root):
    seeds = write_seeds(data_root, [("W99", "http://127.0.0.1:9/index.html")])
    out = data_root / "recon" / "run-2"
    proc = run_recon("--seeds", str(seeds), "--out", str(out), "--rate", "0")
    assert proc.returncode == 0, proc.stderr
    report = json.loads((out / "report.json").read_text())
    counts = report["seeds"][0]["counts"]
    assert counts["in_scope"] == 1
    assert counts["fetched"] == 0
