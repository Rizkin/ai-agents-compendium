"""Validator registry (spec 4.3): job type -> pydantic schema + semantic checks."""

from __future__ import annotations

_REGISTRY: dict[str, tuple] = {}


def register(job_type: str, schema, checks=()) -> None:
    _REGISTRY[job_type] = (schema, tuple(checks))


def registered() -> tuple[str, ...]:
    return tuple(sorted(_REGISTRY))


def validate(job_type: str, output: dict) -> list[str]:
    """Schema first, then semantic checks. Empty list means the output is valid."""
    entry = _REGISTRY.get(job_type)
    if entry is None:
        return [f"no validator registered for job type {job_type!r}"]
    schema, checks = entry
    try:
        schema.model_validate(output)
    except ValueError as exc:
        return [f"schema validation failed: {exc}"]
    errors = []
    for check in checks:
        message = check(output)
        if message:
            errors.append(message)
    return errors
