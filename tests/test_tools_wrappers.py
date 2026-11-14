import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("tool", ["lanes", "leakscan", "recon"])
def test_tool_wrapper_help(tool):
    script = REPO_ROOT / "tools" / tool
    proc = subprocess.run(
        ["sh", str(script), "--help"],
        check=False,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    assert "usage" in proc.stdout.lower()
