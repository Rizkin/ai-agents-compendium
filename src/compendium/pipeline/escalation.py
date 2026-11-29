"""Escalation (spec 4.3): one Opus decision per exhausted job, each checked
against its own schema."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, TypeAdapter

MAX_REPROMPTS = 2


class AcceptFixed(BaseModel):
    decision: Literal["accept-fixed"]
    fixed_output: dict


class RePrompt(BaseModel):
    decision: Literal["re-prompt"]
    change: str


class Unresolved(BaseModel):
    decision: Literal["UNRESOLVED"]
    reason: str


_DECISION = TypeAdapter(AcceptFixed | RePrompt | Unresolved)


def parse_decision(output):
    """The decision model, or None when the reply fails its schema."""
    if not isinstance(output, dict):
        return None
    try:
        return _DECISION.validate_python(output)
    except ValueError:
        return None


def escalation_prompt(job, errors) -> str:
    return "\n".join(
        [
            "A pipeline job failed validation on its routes.",
            f"job type: {job.job_type}",
            f"prompt version: {job.prompt_version}",
            f"validator errors: {'; '.join(errors)}",
            "--- original prompt ---",
            job.prompt,
            "---",
            "Reply with exactly one JSON object and no other text, one of:",
            '{"decision": "accept-fixed", "fixed_output": <a valid output for the job>}',
            '{"decision": "re-prompt", "change": "<the stated change to the prompt>"}',
            '{"decision": "UNRESOLVED", "reason": "<why it cannot be resolved>"}',
        ]
    )
