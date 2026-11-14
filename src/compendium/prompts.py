"""Prompt template loading and rendering."""

from __future__ import annotations

from pathlib import Path

from compendium.job_types import JobType

PROMPTS_DIR = Path(__file__).resolve().parents[2] / "prompts"


def load_prompt(job_type: JobType | str, version: str = "v1") -> str:
    resolved = job_type if isinstance(job_type, JobType) else JobType(job_type)
    return (PROMPTS_DIR / f"{resolved.value}.{version}.md").read_text()


def render_prompt(job_type: JobType | str, **fields: object) -> str:
    text = load_prompt(job_type)
    for key, value in fields.items():
        text = text.replace("{{" + key + "}}", str(value))
    return text
