"""Job types the prompt pipeline dispatches to."""

from __future__ import annotations

from enum import Enum


class JobType(str, Enum):
    CARD = "card"
    TAXONOMY = "taxonomy"
    OVERLAP = "overlap"
    DELTA = "delta"
    CURRENT_STATE = "current_state"
    TRIAGE = "triage"
    PAGE_CARD = "page_card"
    WEB_SUPPLEMENT = "web_supplement"
    PRIMER = "primer"
    LAB = "lab"
    QUIZ = "quiz"
    RUNBOOK = "runbook"
    TREE = "tree"
    SCHEDULE = "schedule"
    ASSESSMENT = "assessment"
    REVIEW = "review"
    ESCALATION = "escalation"
