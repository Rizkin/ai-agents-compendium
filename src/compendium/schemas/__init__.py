"""Pydantic output schemas for every job type."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from compendium.job_types import JobType


class Claim(BaseModel):
    claim_id: str
    text: str
    anchor: str

    @field_validator("anchor")
    @classmethod
    def _anchor_word_limit(cls, value: str) -> str:
        if len(value.split()) > 12:
            raise ValueError("anchor exceeds twelve words")
        return value


class Region(BaseModel):
    region_id: str
    topic_tags: list[str]
    key_claims: list[Claim] = Field(min_length=5, max_length=15)
    concepts: list[str]
    techniques: list[str]
    prerequisites: list[str]
    has_code: bool
    has_figures: bool
    dated_risk: bool


class CardOutput(BaseModel):
    regions: list[Region]


class Topic(BaseModel):
    id: str
    title: str
    jd_tags: list[str]
    prerequisites: list[str]
    phase: str
    track: Literal["core", "deep_dive"]


class TaxonomyOutput(BaseModel):
    topics: list[Topic] = Field(min_length=80, max_length=140)


class ClaimCoverage(BaseModel):
    claim_id: str
    covered_by_region_id: str | None
    evidence_anchor: str | None


class CanonicalPick(BaseModel):
    region_id: str
    reason: str


class Pair(BaseModel):
    canonical_region_id: str
    other_region_id: str
    claims: list[ClaimCoverage]
    canonical_pick: CanonicalPick


class OverlapOutput(BaseModel):
    pairs: list[Pair]


class DeltaEntry(BaseModel):
    claim_id: str
    book: str
    page: int
    anchor: str


class DeltaOutput(BaseModel):
    entries: list[DeltaEntry]


class CurrentStateClaim(BaseModel):
    claim_id: str
    status: Literal["still_true", "changed", "unknown"]
    quote: str
    url: str
    retrieval_date: str


class CurrentStateOutput(BaseModel):
    claims: list[CurrentStateClaim]


class TriageRow(BaseModel):
    url: str
    label: Literal["relevant", "maybe", "irrelevant"]
    topic_ids: list[str]
    fetch: bool | None
    fetch_reason: str | None


class TriageOutput(BaseModel):
    urls: list[TriageRow]


class KeyFact(BaseModel):
    fact: str
    quote: str


class PageCardOutput(BaseModel):
    url: str
    topics: list[str]
    key_facts: list[KeyFact]
    has_code: bool
    version_signals: list[str]


class SupplementPoint(BaseModel):
    point: str
    url: str


class WebSupplementOutput(BaseModel):
    points: list[SupplementPoint]


class PrimerClaim(BaseModel):
    text: str
    region_id: str
    label: Literal["ADDED", "DATED", "UNVERIFIED", "UNRESOLVED"]


class PrimerOutput(BaseModel):
    objective: str
    problem_solved: str
    why_it_works: str
    when_to_use: str
    when_not_to_use: str
    links_to_earlier_units: list[str]
    cross_book_disagreements: list[str]
    see_it_work_pointers: list[str]
    claims: list[PrimerClaim]


class LabStep(BaseModel):
    action: str
    method: str
    reason: str
    expected_observation: str
    verification: str
    recovery: str


class Scenario(BaseModel):
    kind: Literal["design", "diagnosis"]
    prompt: str
    key: str


class LabOutput(BaseModel):
    title: str
    steps: list[LabStep]
    reference_solution: str
    expected_output: str
    scenarios: list[Scenario]


class Question(BaseModel):
    id: str
    kind: Literal["mcq", "short_answer", "mechanism", "error_diagnosis", "application"]
    prompt: str
    options: list[str] | None
    answer: str
    region_id: str


class QuizOutput(BaseModel):
    questions: list[Question]


class RunbookStep(BaseModel):
    action: str
    expected_result: str


class RunbookOutput(BaseModel):
    title: str
    trigger: str
    steps: list[RunbookStep]
    source_refs: list[str]
    troubleshooting: str
    resume_point: str


class TreeNode(BaseModel):
    id: str
    question: str
    yes: str | None
    no: str | None
    runbook_id: str | None
    symptom: str | None


class SymptomCause(BaseModel):
    symptom: str
    cause: str
    runbook_id: str


class TreeOutput(BaseModel):
    nodes: list[TreeNode]
    symptom_cause_table: list[SymptomCause]


class ScheduleDay(BaseModel):
    mission: str
    region_ids: list[str]
    lab_id: str | None
    checks: list[str]
    next_action: str


class ScheduleWeek(BaseModel):
    contract: str
    checkpoint: str


class RevisionSlot(BaseModel):
    after_day: int
    interval_days: int


class ScheduleOutput(BaseModel):
    days: list[ScheduleDay]
    weeks: list[ScheduleWeek]
    revision_slots: list[RevisionSlot]
    jd_fast_track: list[str]


class WeeklyAssessment(BaseModel):
    week: int
    summary: str


class Capstone(BaseModel):
    title: str
    objective: str
    scenario: str
    tasks: list[str]
    deliverable: str
    rubric: str
    timebox: str


class AssessmentOutput(BaseModel):
    weekly_assessments: list[WeeklyAssessment]
    mini_capstones: list[Capstone]
    final_mastery_assessment: Capstone
    rubrics: list[str]


class ReviewPoint(BaseModel):
    point: str
    severity: Literal["blocker", "major", "minor"]


class ReviewOutput(BaseModel):
    verdict: Literal["PASS", "FAIL"]
    points: list[ReviewPoint]


class EscalationOutput(BaseModel):
    decision: Literal["accept_fixed", "re_prompt", "unresolved"]
    fixed_output: str | None
    change: str | None
    reason: str | None


SCHEMAS: dict[JobType, type[BaseModel]] = {
    JobType.CARD: CardOutput,
    JobType.TAXONOMY: TaxonomyOutput,
    JobType.OVERLAP: OverlapOutput,
    JobType.DELTA: DeltaOutput,
    JobType.CURRENT_STATE: CurrentStateOutput,
    JobType.TRIAGE: TriageOutput,
    JobType.PAGE_CARD: PageCardOutput,
    JobType.WEB_SUPPLEMENT: WebSupplementOutput,
    JobType.PRIMER: PrimerOutput,
    JobType.LAB: LabOutput,
    JobType.QUIZ: QuizOutput,
    JobType.RUNBOOK: RunbookOutput,
    JobType.TREE: TreeOutput,
    JobType.SCHEDULE: ScheduleOutput,
    JobType.ASSESSMENT: AssessmentOutput,
    JobType.REVIEW: ReviewOutput,
    JobType.ESCALATION: EscalationOutput,
}
