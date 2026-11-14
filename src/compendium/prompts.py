"""Prompt template loading and rendering."""

from __future__ import annotations

import re
from pathlib import Path

from compendium.job_types import JobType

PROMPTS_DIR = Path(__file__).resolve().parents[2] / "prompts"

PLACEHOLDER_PATTERN = re.compile(r"\{\{(\w+)\}\}")


def load_prompt(job_type: JobType | str, version: str = "v1") -> str:
    resolved = job_type if isinstance(job_type, JobType) else JobType(job_type)
    return (PROMPTS_DIR / f"{resolved.value}.{version}.md").read_text()


def render_prompt(job_type: JobType | str, **fields: object) -> str:
    text = load_prompt(job_type)
    return PLACEHOLDER_PATTERN.sub(
        lambda match: str(fields[match.group(1)])
        if match.group(1) in fields
        else match.group(0),
        text,
    )
