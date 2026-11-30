"""Deterministic normalization, classification and anti-ghost-job filters (Phase 3)."""

from job_tracker.filters.ghost_jobs import (
    SeenLedger,
    dedupe_jobs,
    evergreen_match,
    normalize_title,
)
from job_tracker.filters.language import check_english_friendly
from job_tracker.filters.location import normalize_location
from job_tracker.filters.roles import classify_role
from job_tracker.filters.seniority import classify_seniority

__all__ = [
    "SeenLedger",
    "check_english_friendly",
    "classify_role",
    "classify_seniority",
    "dedupe_jobs",
    "evergreen_match",
    "normalize_location",
    "normalize_title",
]
