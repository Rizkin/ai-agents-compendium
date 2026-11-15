"""Schema and semantic validation for job outputs."""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field

from pydantic import ValidationError

from compendium.job_types import JobType
from compendium.schemas import (
    SCHEMAS,
    AssessmentOutput,
    CardOutput,
    CurrentStateOutput,
    DeltaOutput,
    EscalationOutput,
    LabOutput,
    OverlapOutput,
    PageCardOutput,
    PrimerOutput,
    QuizOutput,
    ReviewOutput,
    RunbookOutput,
    ScheduleOutput,
    TaxonomyOutput,
    TreeOutput,
    TriageOutput,
    WebSupplementOutput,
)

ANCHOR_THRESHOLD = 0.95
CAPSTONE_FIELDS = (
    "title",
    "objective",
    "scenario",
    "tasks",
    "deliverable",
    "rubric",
    "timebox",
)

QUIZ_KINDS = ("mcq", "short_answer", "mechanism", "error_diagnosis", "application")

_TRANSLATION = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
    }
)


@dataclass(frozen=True)
class ValidationContext:
    region_texts: dict[str, str] = field(default_factory=dict)
    tag_vocabulary: tuple[str, ...] = ()
    jd_sections: tuple[str, ...] = ()
    card_tags: tuple[str, ...] = ()
    claim_ids: tuple[str, ...] = ()
    uncovered_claim_ids: tuple[str, ...] = ()
    page_texts: dict[str, str] = field(default_factory=dict)
    snapshots: dict[str, str] = field(default_factory=dict)
    source_urls: tuple[str, ...] = ()
    urls: tuple[str, ...] = ()
    topic_ids: tuple[str, ...] = ()
    carded_urls: tuple[str, ...] = ()
    book_claims: tuple[str, ...] = ()
    region_ids: tuple[str, ...] = ()
    runbook_ids: tuple[str, ...] = ()


@dataclass
class Failure:
    code: str
    path: str
    message: str


@dataclass
class ValidationResult:
    job_type: JobType
    ok: bool
    failures: list[Failure] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


DEFERRED_NOTES: dict[JobType, str] = {
    JobType.LAB: "deferred: sandbox execution checks (V7 run) are out of scope",
    JobType.RUNBOOK: "deferred: runbook lint checks (V12) are out of scope",
    JobType.SCHEDULE: "deferred: schedule checks (V11) are out of scope",
    JobType.TREE: "deferred: the dot-compile check is out of scope",
}


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.translate(_TRANSLATION).casefold()).strip()


def _is_found(needle: str, haystack: str) -> bool:
    normalized = _normalize(needle)
    return bool(normalized) and normalized in _normalize(haystack)


def _has_cycle(graph: dict[str, list[str]]) -> bool:
    visited: set[str] = set()
    active: set[str] = set()

    def visit(node: str) -> bool:
        if node in visited:
            return False
        if node in active:
            return True
        active.add(node)
        for neighbor in graph.get(node, []):
            if neighbor in graph and visit(neighbor):
                return True
        active.remove(node)
        visited.add(node)
        return False

    return any(visit(node) for node in graph if node not in visited)


def _validate_card(model: CardOutput, context: ValidationContext) -> list[Failure]:
    failures: list[Failure] = []
    supplied_ids = set(context.region_texts)
    if supplied_ids:
        present_ids = {region.region_id for region in model.regions}
        for region_id in sorted(supplied_ids - present_ids):
            failures.append(
                Failure(
                    "region_missing",
                    f"regions.{region_id}",
                    "a supplied region is absent from the output",
                )
            )
    for region in model.regions:
        text = context.region_texts.get(region.region_id, "")
        total = len(region.key_claims)
        found = sum(1 for claim in region.key_claims if _is_found(claim.anchor, text))
        if total and found / total < ANCHOR_THRESHOLD:
            failures.append(
                Failure(
                    "anchor_not_found",
                    f"regions.{region.region_id}",
                    "claim anchors are missing from the region text",
                )
            )
        for tag in region.topic_tags:
            if tag not in context.tag_vocabulary:
                failures.append(
                    Failure(
                        "tag_not_in_vocabulary",
                        f"regions.{region.region_id}.topic_tags",
                        "topic tag is not in the allowed vocabulary",
                    )
                )
    return failures


def _validate_taxonomy(model: TaxonomyOutput, context: ValidationContext) -> list[Failure]:
    failures: list[Failure] = []
    counts = Counter(topic.id for topic in model.topics)
    for topic_id, count in counts.items():
        for _ in range(count - 1):
            failures.append(
                Failure(
                    "duplicate_topic_id",
                    f"topics.{topic_id}",
                    "a topic id appears more than once",
                )
            )
    graph: dict[str, list[str]] = {}
    for topic in model.topics:
        graph.setdefault(topic.id, list(topic.prerequisites))
    if _has_cycle(graph):
        failures.append(
            Failure("prereq_cycle", "topics", "the prerequisite graph contains a cycle")
        )
    for topic in model.topics:
        for prerequisite in topic.prerequisites:
            if prerequisite not in graph:
                failures.append(
                    Failure(
                        "unknown_prereq",
                        f"topics.{topic.id}.prerequisites",
                        "a prerequisite id is not a known topic",
                    )
                )
    used_tags = {tag for topic in model.topics for tag in topic.jd_tags}
    for tag in context.card_tags:
        if tag not in used_tags:
            failures.append(
                Failure("card_tag_unmapped", "topics", "a card tag is not mapped to any topic")
            )
    for section in context.jd_sections:
        if section not in used_tags:
            failures.append(
                Failure(
                    "jd_section_missing",
                    "topics",
                    "a job description section is not covered by any topic",
                )
            )
    return failures


def _validate_overlap(model: OverlapOutput, context: ValidationContext) -> list[Failure]:
    failures: list[Failure] = []
    counts = Counter(coverage.claim_id for pair in model.pairs for coverage in pair.claims)
    for claim_id, count in counts.items():
        if count > 1:
            failures.append(
                Failure(
                    "claim_duplicate",
                    f"pairs.{claim_id}",
                    "a claim id is covered by more than one coverage row",
                )
            )
    seen = set(counts)
    expected = set(context.claim_ids)
    for claim_id in context.claim_ids:
        if claim_id not in seen:
            failures.append(
                Failure(
                    "claim_unaccounted",
                    "pairs",
                    "a context claim id is not covered by any pair",
                )
            )
    for claim_id in sorted(seen - expected):
        failures.append(
            Failure("claim_unknown", f"pairs.{claim_id}", "a covered claim id is not known")
        )
    for pair in model.pairs:
        for coverage in pair.claims:
            if coverage.covered_by_region_id is None:
                continue
            text = context.region_texts.get(coverage.covered_by_region_id, "")
            if not _is_found(coverage.evidence_anchor or "", text):
                failures.append(
                    Failure(
                        "anchor_not_found",
                        f"pairs.{pair.canonical_region_id}.claims.{coverage.claim_id}",
                        "an evidence anchor is missing from its region text",
                    )
                )
    return failures


def _validate_delta(model: DeltaOutput, context: ValidationContext) -> list[Failure]:
    failures: list[Failure] = []
    counts = Counter(entry.claim_id for entry in model.entries)
    expected = set(context.uncovered_claim_ids)
    for claim_id in context.uncovered_claim_ids:
        if counts.get(claim_id, 0) == 0:
            failures.append(
                Failure("claim_missing", "entries", "an uncovered claim has no delta entry")
            )
    for claim_id, count in counts.items():
        if count > 1:
            failures.append(
                Failure(
                    "entry_duplicate",
                    f"entries.{claim_id}",
                    "a claim has more than one delta entry",
                )
            )
    for claim_id in sorted(counts.keys() - expected):
        failures.append(
            Failure(
                "claim_unknown",
                f"entries.{claim_id}",
                "a delta entry names a claim outside the uncovered set",
            )
        )
    for entry in model.entries:
        text = context.page_texts.get(f"{entry.book}:{entry.page}", "")
        if not _is_found(entry.anchor, text):
            failures.append(
                Failure(
                    "anchor_not_found_on_page",
                    f"entries.{entry.claim_id}",
                    "a claim anchor is missing from the cited page",
                )
            )
    return failures


def _validate_current_state(
    model: CurrentStateOutput, context: ValidationContext
) -> list[Failure]:
    failures: list[Failure] = []
    for claim in model.claims:
        if claim.url not in context.source_urls:
            failures.append(
                Failure(
                    "url_not_in_sources",
                    f"claims.{claim.claim_id}",
                    "a claim url is not one of the known sources",
                )
            )
        elif not _is_found(claim.quote, context.snapshots.get(claim.url, "")):
            failures.append(
                Failure(
                    "quote_not_in_snapshot",
                    f"claims.{claim.claim_id}",
                    "a claim quote is missing from its snapshot",
                )
            )
    return failures


def _validate_triage(model: TriageOutput, context: ValidationContext) -> list[Failure]:
    failures: list[Failure] = []
    counts = Counter(row.url for row in model.urls)
    for url in context.urls:
        if counts.get(url, 0) == 0:
            failures.append(
                Failure("url_unlabeled", f"urls.{url}", "a triage url has no row")
            )
    for url, count in counts.items():
        if count > 1:
            failures.append(
                Failure("url_duplicate", f"urls.{url}", "a triage url has more than one row")
            )
    known_urls = set(context.urls)
    for row in model.urls:
        if row.url not in known_urls:
            failures.append(
                Failure(
                    "url_unknown",
                    f"urls.{row.url}",
                    "a triage url is not in the candidate set",
                )
            )
    known_topics = set(context.topic_ids)
    for row in model.urls:
        for topic_id in row.topic_ids:
            if topic_id not in known_topics:
                failures.append(
                    Failure(
                        "unknown_topic_id",
                        f"urls.{row.url}.topic_ids",
                        "a triage row names an unknown topic id",
                    )
                )
    return failures


def _validate_page_card(model: PageCardOutput, context: ValidationContext) -> list[Failure]:
    failures: list[Failure] = []
    text = context.snapshots.get(model.url, "")
    for index, key_fact in enumerate(model.key_facts):
        if not _is_found(key_fact.quote, text):
            failures.append(
                Failure(
                    "quote_not_in_snapshot",
                    f"key_facts.{index}",
                    "a key fact quote is missing from the snapshot",
                )
            )
    return failures


def _validate_web_supplement(
    model: WebSupplementOutput, context: ValidationContext
) -> list[Failure]:
    failures: list[Failure] = []
    book_claims = {_normalize(claim) for claim in context.book_claims}
    for index, point in enumerate(model.points):
        if point.url not in context.carded_urls:
            failures.append(
                Failure(
                    "url_not_carded",
                    f"points.{index}",
                    "a point url has no page card",
                )
            )
        if _normalize(point.point) in book_claims:
            failures.append(
                Failure(
                    "duplicates_book_claim",
                    f"points.{index}",
                    "a point repeats a known book claim",
                )
            )
    return failures


def _validate_primer(model: PrimerOutput, context: ValidationContext) -> list[Failure]:
    failures: list[Failure] = []
    known_regions = set(context.region_ids)
    for index, claim in enumerate(model.claims):
        if claim.region_id not in known_regions:
            failures.append(
                Failure(
                    "region_not_cited",
                    f"claims.{index}",
                    "a primer claim cites an unknown region",
                )
            )
    return failures


def _validate_lab(model: LabOutput, context: ValidationContext) -> list[Failure]:
    return []


def _validate_quiz(model: QuizOutput, context: ValidationContext) -> list[Failure]:
    failures: list[Failure] = []
    if len(model.questions) < 20:
        failures.append(
            Failure("too_few_questions", "questions", "the quiz has fewer than twenty questions")
        )
    present = {question.kind for question in model.questions}
    for kind in QUIZ_KINDS:
        if kind not in present:
            failures.append(
                Failure("kind_missing", f"questions.{kind}", "a quiz kind is missing")
            )
    known_regions = set(context.region_ids)
    for question in model.questions:
        if question.kind == "mcq" and (
            not question.options or question.answer not in question.options
        ):
            failures.append(
                Failure(
                    "mcq_key_invalid",
                    f"questions.{question.id}",
                    "an mcq answer is not one of its options",
                )
            )
        if question.region_id not in known_regions:
            failures.append(
                Failure(
                    "region_not_cited",
                    f"questions.{question.id}",
                    "a question cites an unknown region",
                )
            )
    return failures


def _validate_runbook(model: RunbookOutput, context: ValidationContext) -> list[Failure]:
    return []


def _validate_tree(model: TreeOutput, context: ValidationContext) -> list[Failure]:
    failures: list[Failure] = []
    known_runbooks = set(context.runbook_ids)
    node_ids = {node.id for node in model.nodes}
    for node in model.nodes:
        for branch in ("yes", "no"):
            target = getattr(node, branch)
            if target is not None and target not in node_ids:
                failures.append(
                    Failure(
                        "unknown_branch_target",
                        f"nodes.{node.id}.{branch}",
                        "a branch target is not a known node",
                    )
                )
    for node in model.nodes:
        if node.yes is None and node.no is None and node.runbook_id not in known_runbooks:
            failures.append(
                Failure(
                    "runbook_not_cited",
                    f"nodes.{node.id}",
                    "a leaf node cites no known runbook",
                )
            )
    for index, row in enumerate(model.symptom_cause_table):
        if row.runbook_id not in known_runbooks:
            failures.append(
                Failure(
                    "runbook_not_cited",
                    f"symptom_cause_table.{index}",
                    "a symptom row cites no known runbook",
                )
            )
    return failures


def _validate_schedule(model: ScheduleOutput, context: ValidationContext) -> list[Failure]:
    return []


def _capstone_field_ok(value: object) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        return bool(value)
    return bool(value)


def _validate_assessment(model: AssessmentOutput, context: ValidationContext) -> list[Failure]:
    failures: list[Failure] = []
    if len(model.mini_capstones) != 5:
        failures.append(
            Failure("capstone_count", "mini_capstones", "the assessment needs five mini capstones")
        )
    for index, capstone in enumerate(model.mini_capstones):
        for name in CAPSTONE_FIELDS:
            if not _capstone_field_ok(getattr(capstone, name)):
                failures.append(
                    Failure(
                        "capstone_field_missing",
                        f"mini_capstones.{index}.{name}",
                        "a capstone field is empty",
                    )
                )
    for name in CAPSTONE_FIELDS:
        if not _capstone_field_ok(getattr(model.final_mastery_assessment, name)):
            failures.append(
                Failure(
                    "capstone_field_missing",
                    f"final_mastery_assessment.{name}",
                    "a capstone field is empty",
                )
            )
    return failures


def _validate_review(model: ReviewOutput, context: ValidationContext) -> list[Failure]:
    if model.verdict == "FAIL" and not model.points:
        return [
            Failure("fail_without_points", "points", "the verdict carries no review points")
        ]
    return []


def _present(value: str | None) -> bool:
    return value is not None and bool(value.strip())


def _validate_escalation(model: EscalationOutput, context: ValidationContext) -> list[Failure]:
    if model.decision == "accept_fixed" and not _present(model.fixed_output):
        return [
            Failure(
                "missing_fixed_output",
                "fixed_output",
                "the decision carries no fixed output",
            )
        ]
    if model.decision == "re_prompt" and not _present(model.change):
        return [Failure("missing_change", "change", "the decision carries no change")]
    if model.decision == "unresolved" and not _present(model.reason):
        return [Failure("missing_reason", "reason", "the decision carries no reason")]
    return []


VALIDATORS: dict[JobType, object] = {
    JobType.CARD: _validate_card,
    JobType.TAXONOMY: _validate_taxonomy,
    JobType.OVERLAP: _validate_overlap,
    JobType.DELTA: _validate_delta,
    JobType.CURRENT_STATE: _validate_current_state,
    JobType.TRIAGE: _validate_triage,
    JobType.PAGE_CARD: _validate_page_card,
    JobType.WEB_SUPPLEMENT: _validate_web_supplement,
    JobType.PRIMER: _validate_primer,
    JobType.LAB: _validate_lab,
    JobType.QUIZ: _validate_quiz,
    JobType.RUNBOOK: _validate_runbook,
    JobType.TREE: _validate_tree,
    JobType.SCHEDULE: _validate_schedule,
    JobType.ASSESSMENT: _validate_assessment,
    JobType.REVIEW: _validate_review,
    JobType.ESCALATION: _validate_escalation,
}


def _error_path(error: dict) -> str:
    return ".".join(str(part) for part in error.get("loc", ()))


def _error_message(error: dict) -> str:
    path = _error_path(error)
    if path:
        return f"{error.get('type')} at {path}"
    return str(error.get("type"))


def _coerce(output: object) -> tuple[dict | None, list[Failure]]:
    if isinstance(output, dict):
        return output, []
    if isinstance(output, str):
        try:
            data = json.loads(output)
        except RecursionError:
            return None, [Failure("schema_invalid", "", "output JSON nests too deeply")]
        except (ValueError, TypeError):
            return None, [Failure("schema_invalid", "", "output is not valid JSON")]
        if not isinstance(data, dict):
            return None, [Failure("schema_invalid", "", "output JSON is not an object")]
        return data, []
    return None, [Failure("schema_invalid", "", "output is not a JSON object")]


def validate(
    job_type: JobType | str,
    output: dict | str,
    context: ValidationContext | None = None,
) -> ValidationResult:
    resolved = job_type if isinstance(job_type, JobType) else JobType(job_type)
    active_context = context if context is not None else ValidationContext()
    failures: list[Failure] = []
    data, parse_failures = _coerce(output)
    failures.extend(parse_failures)
    if data is not None:
        try:
            model = SCHEMAS[resolved].model_validate(data)
        except ValidationError as exc:
            for error in exc.errors():
                failures.append(
                    Failure("schema_invalid", _error_path(error), _error_message(error))
                )
        except RecursionError:
            failures.append(
                Failure("schema_invalid", "", "output JSON nests too deeply")
            )
        else:
            failures.extend(VALIDATORS[resolved](model, active_context))
    notes = [DEFERRED_NOTES[resolved]] if resolved in DEFERRED_NOTES else []
    return ValidationResult(
        job_type=resolved,
        ok=not failures,
        failures=failures,
        notes=notes,
    )
