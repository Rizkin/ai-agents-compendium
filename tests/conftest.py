import json

import pytest


@pytest.fixture
def data_root(tmp_path, monkeypatch):
    root = tmp_path / "compendium-data"
    (root / "gates").mkdir(parents=True)
    monkeypatch.setenv("COMPENDIUM_DATA", str(root))
    return root


def write_gate(root, task_id, payload):
    path = root / "gates" / f"{task_id}.json"
    path.write_text(json.dumps(payload))
    return path
