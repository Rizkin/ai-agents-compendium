from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

ENV_DATA = "COMPENDIUM_DATA"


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


def resolve_gate_path(value: str) -> Path:
    path = Path(value).expanduser()
    if path.is_absolute():
        return path
    if "/" in value or path.suffix == ".json":
        return data_root() / path
    return gate_path(value)


def read_gate(value: str) -> Gate:
    try:
        path = resolve_gate_path(value)
        payload = json.loads(path.read_text())
        status = payload["status"]
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        return Gate(task_id=value, status="FAIL", counts={}, timestamp=None)
    return Gate(
        task_id=value,
        status=status,
        counts=payload.get("counts") or {},
        timestamp=payload.get("timestamp"),
    )
