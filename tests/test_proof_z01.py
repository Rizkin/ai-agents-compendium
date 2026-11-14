from pathlib import Path

PROOF = Path(__file__).resolve().parents[1] / "docs" / "proof" / "Z-01.txt"


def test_proof_file_exists():
    assert PROOF.is_file()


def test_proof_file_has_expected_line():
    assert PROOF.read_text().splitlines() == ["proof Z-01 ok"]
