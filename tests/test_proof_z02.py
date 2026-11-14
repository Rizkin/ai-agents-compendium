from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_proof_z02():
    proof = REPO_ROOT / "docs" / "proof" / "Z-02.txt"
    assert proof.exists()
    assert proof.read_text().splitlines() == ["proof Z-02 ok"]
