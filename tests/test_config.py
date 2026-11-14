import json
from pathlib import Path

from compendium.config import data_root, gate_file_status, gate_path, read_gate
from conftest import write_gate


def test_data_root_default_is_learning_dir(monkeypatch):
    monkeypatch.delenv("COMPENDIUM_DATA", raising=False)
    assert data_root() == Path.home() / "learning" / "compendium-data"


def test_data_root_override_from_env(monkeypatch):
    monkeypatch.setenv("COMPENDIUM_DATA", "/tmp/env-chosen-root")
    assert data_root() == Path("/tmp/env-chosen-root")


def test_gate_path_is_under_gates_dir(data_root):
    assert gate_path("C-07") == data_root / "gates" / "C-07.json"


def test_read_gate_parses_pass_with_counts_and_timestamp(data_root):
    write_gate(
        data_root,
        "C-07",
        {"status": "PASS", "counts": {"pages": 312}, "timestamp": "2026-11-14T00:00:00Z"},
    )
    gate = read_gate("C-07")
    assert gate.status == "PASS"
    assert gate.counts == {"pages": 312}
    assert gate.timestamp == "2026-11-14T00:00:00Z"


def test_read_gate_missing_file_is_not_pass(data_root):
    assert read_gate("C-99").status == "FAIL"


def test_read_gate_fail_status(data_root):
    write_gate(data_root, "C-08", {"status": "FAIL", "counts": {"failed": 2}})
    assert read_gate("C-08").status == "FAIL"


def test_read_gate_follows_data_root_override(tmp_path, monkeypatch):
    first = tmp_path / "first-data"
    second = tmp_path / "second-data"
    for root in (first, second):
        (root / "gates").mkdir(parents=True)
    monkeypatch.setenv("COMPENDIUM_DATA", str(first))
    (first / "gates" / "C-10.json").write_text(json.dumps({"status": "PASS"}))
    assert read_gate("C-10").status == "PASS"
    monkeypatch.setenv("COMPENDIUM_DATA", str(second))
    assert read_gate("C-10").status == "FAIL"


def test_read_gate_missing_or_unreadable_is_fail(data_root):
    assert read_gate("C-99").status == "FAIL"
    (data_root / "gates" / "C-98.json").write_text("{not json")
    assert read_gate("C-98").status == "FAIL"


def test_gate_file_status_missing_or_malformed_is_none(data_root):
    assert gate_file_status("C-99") is None
    (data_root / "gates" / "C-98.json").write_text("{not json")
    assert gate_file_status("C-98") is None


def test_gate_file_status_returns_parsed_status(data_root):
    write_gate(data_root, "C-07", {"status": "PASS", "counts": {}})
    assert gate_file_status("C-07") == "PASS"
    write_gate(data_root, "C-08", {"status": "FAIL", "counts": {}})
    assert gate_file_status("C-08") == "FAIL"
