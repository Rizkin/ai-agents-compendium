import json
from pathlib import Path

from compendium.config import data_root, gate_path, read_gate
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


def test_read_gate_absolute_path_used_as_is(data_root, tmp_path):
    path = tmp_path / "elsewhere" / "C-10.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"status": "PASS"}))
    assert read_gate(str(path)).status == "PASS"


def test_read_gate_relative_path_under_data_root(data_root):
    (data_root / "gates" / "C-10.json").write_text(json.dumps({"status": "PASS"}))
    assert read_gate("gates/C-10.json").status == "PASS"


def test_read_gate_tilde_path_uses_home(data_root, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    path = tmp_path / "learning" / "compendium-data" / "gates" / "C-10.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"status": "PASS"}))
    assert read_gate("~/learning/compendium-data/gates/C-10.json").status == "PASS"


def test_read_gate_unknown_tilde_user_is_fail():
    assert read_gate("~nonexistent-user-xyz/gate.json").status == "FAIL"


def test_read_gate_path_missing_or_unreadable_is_fail(data_root):
    assert read_gate(str(data_root / "gates" / "nope.json")).status == "FAIL"
    broken = data_root / "gates" / "broken.json"
    broken.write_text("{not json")
    assert read_gate(str(broken)).status == "FAIL"
