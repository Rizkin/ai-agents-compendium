import json
from pathlib import Path

import pytest

from compendium.job_types import JobType
from compendium.prompts import load_prompt, render_prompt
from compendium.schemas import SCHEMAS
from compendium.validators import VALIDATORS, ValidationContext, validate

FIXTURES = Path(__file__).parent / "fixtures" / "prompts"
JOB_TYPES = list(JobType)

EXPECTED_BAD: dict[str, str] = {
    "card": "anchor_not_found",
    "taxonomy": "prereq_cycle",
    "overlap": "claim_unaccounted",
    "delta": "claim_missing",
    "current_state": "quote_not_in_snapshot",
    "triage": "url_unlabeled",
    "page_card": "quote_not_in_snapshot",
    "web_supplement": "url_not_carded",
    "primer": "region_not_cited",
    "lab": "schema_invalid",
    "quiz": "too_few_questions",
    "runbook": "schema_invalid",
    "tree": "schema_invalid",
    "schedule": "schema_invalid",
    "assessment": "capstone_field_missing",
    "review": "fail_without_points",
    "escalation": "missing_reason",
}

SCHEMA_FIELD_NAMES = frozenset(
    [
        "regions",
        "region_id",
        "topic_tags",
        "key_claims",
        "concepts",
        "techniques",
        "prerequisites",
        "has_code",
        "has_figures",
        "dated_risk",
        "claim_id",
        "text",
        "anchor",
        "topics",
        "id",
        "title",
        "jd_tags",
        "phase",
        "track",
        "pairs",
        "canonical_region_id",
        "other_region_id",
        "claims",
        "canonical_pick",
        "covered_by_region_id",
        "evidence_anchor",
        "reason",
        "entries",
        "book",
        "page",
        "status",
        "quote",
        "url",
        "retrieval_date",
        "urls",
        "label",
        "topic_ids",
        "fetch",
        "fetch_reason",
        "key_facts",
        "fact",
        "points",
        "point",
        "objective",
        "problem_solved",
        "why_it_works",
        "when_to_use",
        "when_not_to_use",
        "links_to_earlier_units",
        "cross_book_disagreements",
        "see_it_work_pointers",
        "steps",
        "action",
        "method",
        "expected_observation",
        "verification",
        "recovery",
        "reference_solution",
        "expected_output",
        "scenarios",
        "kind",
        "prompt",
        "key",
        "questions",
        "options",
        "answer",
        "trigger",
        "source_refs",
        "troubleshooting",
        "resume_point",
        "expected_result",
        "nodes",
        "symptom_cause_table",
        "question",
        "yes",
        "no",
        "runbook_id",
        "symptom",
        "cause",
        "days",
        "weeks",
        "revision_slots",
        "jd_fast_track",
        "mission",
        "region_ids",
        "lab_id",
        "checks",
        "next_action",
        "contract",
        "checkpoint",
        "after_day",
        "interval_days",
        "weekly_assessments",
        "mini_capstones",
        "final_mastery_assessment",
        "rubrics",
        "week",
        "summary",
        "scenario",
        "tasks",
        "deliverable",
        "rubric",
        "timebox",
        "verdict",
        "severity",
        "decision",
        "fixed_output",
        "change",
    ]
)

WRONG_SHAPE: dict[str, str] = {
    "card": '{"regions": "invalid"}',
    "taxonomy": '{"topics": "invalid"}',
    "overlap": '{"pairs": "invalid"}',
    "delta": '{"entries": "invalid"}',
    "current_state": '{"claims": "invalid"}',
    "triage": '{"urls": "invalid"}',
    "page_card": '{"url": 123}',
    "web_supplement": '{"points": "invalid"}',
    "primer": '{"objective": 123}',
    "lab": '{"title": 123}',
    "quiz": '{"questions": "invalid"}',
    "runbook": '{"title": 123}',
    "tree": '{"nodes": "invalid"}',
    "schedule": '{"days": "invalid"}',
    "assessment": '{"weekly_assessments": "invalid"}',
    "review": '{"verdict": 123}',
    "escalation": '{"decision": 123}',
}


def fixture(job: str, name: str):
    return json.loads((FIXTURES / job / f"{name}.json").read_text())


def context_for(job: str) -> ValidationContext:
    return ValidationContext(**fixture(job, "context"))


def strings_in(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings_in(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings_in(item)


@pytest.mark.parametrize("job_type", JOB_TYPES)
def test_every_jobtype_has_prompt_schema_validator_and_fixtures(job_type):
    job = job_type.value
    assert load_prompt(job_type).strip()
    assert job_type in SCHEMAS
    assert job_type in VALIDATORS
    for name in ("good", "bad", "context"):
        path = FIXTURES / job / f"{name}.json"
        assert path.exists(), path
        json.loads(path.read_text())


@pytest.mark.parametrize("job_type", JOB_TYPES)
def test_validate_good_fixture_passes(job_type):
    job = job_type.value
    result = validate(job_type, fixture(job, "good"), context_for(job))
    assert result.ok
    assert result.failures == []


@pytest.mark.parametrize("job_type", JOB_TYPES)
def test_validate_bad_fixture_reports_expected_code(job_type):
    job = job_type.value
    result = validate(job_type, fixture(job, "bad"), context_for(job))
    assert not result.ok
    assert result.failures
    assert len(result.failures) == 1
    assert EXPECTED_BAD[job] == result.failures[0].code


def test_unknown_job_type_raises():
    with pytest.raises(ValueError):
        validate("nope", "{}")


def test_deeply_nested_json_is_schema_invalid():
    output = "[" * 20000 + "]" * 20000
    result = validate(JobType.CARD, output)
    assert result.ok is False
    assert any(failure.code == "schema_invalid" for failure in result.failures)


def test_escalation_blank_reason_is_missing():
    output = {"decision": "unresolved", "fixed_output": None, "change": None, "reason": "   "}
    result = validate(JobType.ESCALATION, output)
    assert "missing_reason" in {failure.code for failure in result.failures}


def test_overlap_duplicate_claim_id():
    output = {
        "pairs": [
            {
                "canonical_region_id": "retry-core",
                "other_region_id": "retry-alt",
                "claims": [
                    {
                        "claim_id": "claim-a",
                        "covered_by_region_id": None,
                        "evidence_anchor": None,
                    },
                    {
                        "claim_id": "claim-a",
                        "covered_by_region_id": None,
                        "evidence_anchor": None,
                    },
                ],
                "canonical_pick": {
                    "region_id": "retry-core",
                    "reason": "Synthetic reason.",
                },
            }
        ]
    }
    result = validate(JobType.OVERLAP, output, context_for("overlap"))
    assert "claim_duplicate" in {failure.code for failure in result.failures}


def test_taxonomy_duplicate_topic_id():
    topics = [
        {
            "id": f"t{index:02d}",
            "title": f"Fictional topic {index}",
            "jd_tags": ["retries"],
            "prerequisites": [],
            "phase": "foundation",
            "track": "core",
        }
        for index in range(80)
    ]
    topics[0]["prerequisites"] = ["t00"]
    topics[1]["id"] = "t00"
    result = validate(JobType.TAXONOMY, {"topics": topics})
    assert "duplicate_topic_id" in {failure.code for failure in result.failures}


@pytest.mark.parametrize("job_type", JOB_TYPES)
def test_validate_never_raises_on_bad_output(job_type):
    job = job_type.value
    for output in ("not json", 12345, WRONG_SHAPE[job], "{}"):
        result = validate(job_type, output)
        assert result.ok is False
        if output != "{}":
            assert any(failure.code == "schema_invalid" for failure in result.failures)


def test_failure_messages_leak_no_text():
    job_names = {job_type.value for job_type in JobType}
    for job_type in JOB_TYPES:
        job = job_type.value
        output = fixture(job, "bad")
        context = fixture(job, "context")
        result = validate(job_type, output, ValidationContext(**context))
        leaves = {
            text
            for text in (*strings_in(output), *strings_in(context))
            if len(text) >= 8 and text not in job_names and text not in SCHEMA_FIELD_NAMES
        }
        for failure in result.failures:
            for text in leaves:
                assert text not in failure.message, (job, failure.message, text)


def test_deferred_notes_present():
    for job_type in (JobType.LAB, JobType.RUNBOOK, JobType.SCHEDULE):
        job = job_type.value
        result = validate(job_type, fixture(job, "good"), context_for(job))
        assert any(note.startswith("deferred:") for note in result.notes)
    card = validate(JobType.CARD, fixture("card", "good"), context_for("card"))
    assert card.notes == []


def test_load_prompt_missing_version_raises():
    with pytest.raises(FileNotFoundError):
        load_prompt(JobType.CARD, "v99")


def test_render_prompt_fills_placeholders():
    rendered = render_prompt(JobType.CARD, regions_text="SYNTHETIC_PLACEHOLDER_VALUE")
    assert "{{regions_text}}" not in rendered
    assert "SYNTHETIC_PLACEHOLDER_VALUE" in rendered
