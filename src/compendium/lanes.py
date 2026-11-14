"""Lane driver (spec 4.2): run ready Tasks in up to 5 clone lanes."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from compendium.config import read_gate


@dataclass(frozen=True)
class Task:
    id: str
    status: str
    blocked_by: list[str]
    tier: int | None
    data_gate: str | None
    path: Path


_FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)


def _frontmatter_fields(text: str) -> dict[str, str]:
    match = _FRONTMATTER.match(text)
    if not match:
        return {}
    fields = {}
    for line in match.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip()] = value.strip()
    return fields


def _parse_ids(raw: str) -> list[str]:
    return [part.strip() for part in raw.split(",") if part.strip()]


def parse_task_note(path: Path) -> Task:
    fields = _frontmatter_fields(path.read_text())
    tier_raw = fields.get("tier", "")
    return Task(
        id=fields.get("id") or path.stem,
        status=fields.get("status", ""),
        blocked_by=_parse_ids(fields.get("blocked_by", "")),
        tier=int(tier_raw) if tier_raw.isdigit() else None,
        data_gate=fields.get("data_gate") or None,
        path=path,
    )


def load_tasks(tasks_dir: Path) -> list[Task]:
    return [parse_task_note(p) for p in sorted(tasks_dir.glob("*.md"))]


def gate_passes(task: Task) -> bool:
    if task.data_gate is None:
        return True
    return read_gate(task.data_gate).status == "PASS"


def ready_tasks(tasks_dir: Path) -> list[Task]:
    tasks = {t.id: t for t in load_tasks(tasks_dir)}
    ready = []
    for task in tasks.values():
        if task.status != "todo":
            continue
        deps_ok = all(
            dep in tasks and tasks[dep].status == "done" for dep in task.blocked_by
        )
        if deps_ok and gate_passes(task):
            ready.append(task)
    return ready
