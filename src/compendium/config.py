from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

ENV_DATA = "COMPENDIUM_DATA"
ENV_VAULT = "COMPENDIUM_VAULT"


@dataclass(frozen=True)
class Gate:
    task_id: str
    status: str
    counts: dict
    timestamp: str | None


def data_root() -> Path:
    raw = os.environ.get(ENV_DATA)
    if raw:
        return Path(raw).expanduser()
    return Path.home() / "learning" / "compendium-data"


def gate_path(task_id: str) -> Path:
    return data_root() / "gates" / f"{task_id}.json"


def status_note_path() -> Path:
    raw = os.environ.get(ENV_VAULT)
    base = Path(raw).expanduser() if raw else data_root()
    return base / "pipeline" / "_status.md"


def _parse_gate(task_id: str) -> dict | None:
    try:
        payload = json.loads(gate_path(task_id).read_text())
        payload["status"]
        return payload
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        return None


def gate_file_status(task_id: str) -> str | None:
    """Parsed gate status, or None when the file is absent or unparseable."""
    payload = _parse_gate(task_id)
    return None if payload is None else payload["status"]


def read_gate(task_id: str) -> Gate:
    payload = _parse_gate(task_id)
    if payload is None:
        return Gate(task_id=task_id, status="FAIL", counts={}, timestamp=None)
    return Gate(
        task_id=task_id,
        status=payload["status"],
        counts=payload.get("counts") or {},
        timestamp=payload.get("timestamp"),
    )
