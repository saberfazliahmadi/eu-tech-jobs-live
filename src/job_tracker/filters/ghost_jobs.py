"""4-layer anti-ghost-job engine.

1. Evergreen blacklist (talent pools, open applications...).
2. Title normalization + stable fingerprint ``{company}::{normalized_title}::{country}``.
3. Persistent seen-history ledger (``data/job_seen_history.json``): remembers when every
   relevant posting (by ATS uid *and* by fingerprint) was first/last seen, so reposts with
   a new ATS id or a bumped ``updated_at`` keep their true age. Old entries are pruned.
4. Multi-city deduplication of postings sharing ``(company_slug, normalized_title)``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from job_tracker.filters.language import strip_gender_suffixes
from job_tracker.filters.location import clean_location_text
from job_tracker.models import DatePrecision, NormalizedJob, WorkplaceType

DEFAULT_MAX_AGE_DAYS = 14
DEFAULT_MAX_UPDATED_AGE_DAYS = 7
DEFAULT_PRUNE_AFTER_DAYS = 60
# last_seen_at is only refreshed once it is this old, so the committed ledger does not
# rewrite every entry on every daily run (small git diffs). Pruning tolerance: +7 days.
LAST_SEEN_REFRESH_DAYS = 7
LEDGER_VERSION = 1

# --- Layer 1: evergreen postings -----------------------------------------------------------

EVERGREEN = re.compile(
    r"\b(?:talent\s+(?:pool|community|network|pipeline)|general\s+application|"
    r"spontaneous\s+application|speculative\s+application|unsolicited\s+application|"
    r"open\s+application|initiativbewerbung|candidature\s+spontan[ée]e|future\s+opportunit\w*|"
    r"don'?t\s+see\s+(?:your|the|a)\s+(?:role|job|position)|didn'?t\s+find\s+a\s+suitable|"
    r"expression\s+of\s+interest|evergreen|always\s+hiring|join\s+our\s+(?:team|talent)|"
    r"register\s+your\s+interest|general\s+interest|open\s+to\s+opportunities)\b",
    re.IGNORECASE,
)


def evergreen_match(title: str) -> str | None:
    match = EVERGREEN.search(title)
    return match.group(0) if match else None


# --- Layer 2: normalization & fingerprint --------------------------------------------------

_NON_WORD = re.compile(r"[^\w]+", re.UNICODE)


def normalize_title(title: str) -> str:
    """Lowercase, drop gender suffixes/emoji/punctuation, collapse whitespace."""
    text = clean_location_text(strip_gender_suffixes(title)).casefold()
    return " ".join(_NON_WORD.sub(" ", text).split())


def make_fingerprint(company_slug: str, normalized_title: str, primary_country: str) -> str:
    return f"{company_slug}::{normalized_title}::{primary_country}"


# --- Layer 3: seen-history ledger & freshness ----------------------------------------------


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


@dataclass(slots=True)
class SeenEntry:
    first_seen_at: datetime
    last_seen_at: datetime

    def touch(self, now: datetime) -> None:
        self.first_seen_at = min(self.first_seen_at, now)
        if now - self.last_seen_at >= timedelta(days=LAST_SEEN_REFRESH_DAYS):
            self.last_seen_at = now

    def to_json(self) -> dict[str, str]:
        return {"first_seen_at": _iso(self.first_seen_at), "last_seen_at": _iso(self.last_seen_at)}

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> SeenEntry:
        return cls(_parse(data["first_seen_at"]), _parse(data["last_seen_at"]))


class SeenLedger:
    """first/last-seen timestamps per ATS uid and per fingerprint."""

    def __init__(
        self,
        uids: dict[str, SeenEntry] | None = None,
        fingerprints: dict[str, SeenEntry] | None = None,
    ) -> None:
        self.uids: dict[str, SeenEntry] = uids or {}
        self.fingerprints: dict[str, SeenEntry] = fingerprints or {}

    @classmethod
    def load(cls, path: Path) -> SeenLedger:
        """Load the ledger; a missing file yields an empty ledger."""
        if not path.exists():
            return cls()
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(
            {k: SeenEntry.from_json(v) for k, v in data.get("uids", {}).items()},
            {k: SeenEntry.from_json(v) for k, v in data.get("fingerprints", {}).items()},
        )

    def observe(self, uid: str, fingerprint: str, now: datetime) -> datetime:
        """Record a sighting and return the earliest known first_seen_at (uid or fingerprint)."""
        for store, key in ((self.uids, uid), (self.fingerprints, fingerprint)):
            entry = store.get(key)
            if entry is None:
                store[key] = SeenEntry(now, now)
            else:
                entry.touch(now)
        return min(self.uids[uid].first_seen_at, self.fingerprints[fingerprint].first_seen_at)

    def prune(self, now: datetime, max_idle_days: int = DEFAULT_PRUNE_AFTER_DAYS) -> int:
        """Drop entries not seen for more than ``max_idle_days``; returns how many."""
        cutoff = now - timedelta(days=max_idle_days)
        removed = 0
        for store in (self.uids, self.fingerprints):
            stale = [k for k, v in store.items() if v.last_seen_at < cutoff]
            for key in stale:
                del store[key]
            removed += len(stale)
        return removed

    def to_json(self) -> dict[str, Any]:
        return {
            "version": LEDGER_VERSION,
            "uids": {k: self.uids[k].to_json() for k in sorted(self.uids)},
            "fingerprints": {k: self.fingerprints[k].to_json() for k in sorted(self.fingerprints)},
        }


def effective_published_at(ats_published_at: datetime | None, first_seen_at: datetime) -> datetime:
    """``min(ats_published_at, first_seen_at)``; ``first_seen_at`` when the ATS has no date."""
    if ats_published_at is None:
        return first_seen_at
    return min(ats_published_at, first_seen_at)


def freshness_reason(
    effective_at: datetime,
    precision: DatePrecision,
    now: datetime,
    *,
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
    max_updated_age_days: int = DEFAULT_MAX_UPDATED_AGE_DAYS,
) -> str | None:
    """None if fresh, otherwise a human-readable rejection reason."""
    limit = max_updated_age_days if precision == "updated" else max_age_days
    age = now - effective_at
    if age > timedelta(days=limit):
        return f"stale: {age.days}d old ({precision}, limit {limit}d)"
    return None


# --- Layer 4: multi-city deduplication -----------------------------------------------------

_WORKPLACE_RANK: dict[WorkplaceType, int] = {"Remote": 3, "Hybrid": 2, "On-site": 1, "Unknown": 0}
_MAX_MERGED_LOCATIONS = 6


def clean_salary(value: str | None, max_length: int = 120) -> str | None:
    """Collapse whitespace/newlines and cap overly verbose compensation strings."""
    if not value:
        return None
    text = " ".join(value.split())
    if not text:
        return None
    if len(text) > max_length:
        text = text[: max_length - 1].rstrip(" ,;•-") + "…"
    return text


def _merge_locations(raws: list[str]) -> str:
    unique = list(dict.fromkeys(r for r in raws if r))
    if len(unique) <= _MAX_MERGED_LOCATIONS:
        return "; ".join(unique)
    shown = "; ".join(unique[:_MAX_MERGED_LOCATIONS])
    return f"{shown} (+{len(unique) - _MAX_MERGED_LOCATIONS} more)"


def dedupe_jobs(jobs: list[NormalizedJob]) -> tuple[list[NormalizedJob], int]:
    """Merge postings sharing ``(company_slug, normalized_title)``.

    The canonical posting is the newest (ties: lowest uid). Countries are unioned (canonical
    primary first), the most flexible workplace type wins (Remote > Hybrid > On-site >
    Unknown), and any available salary is kept. Returns ``(jobs, merged_away_count)``.
    """
    groups: dict[tuple[str, str], list[NormalizedJob]] = {}
    for job in jobs:
        groups.setdefault((job.company_slug, normalize_title(job.title)), []).append(job)

    result: list[NormalizedJob] = []
    merged_away = 0
    for group in groups.values():
        if len(group) == 1:
            result.append(group[0])
            continue
        merged_away += len(group) - 1
        ordered = sorted(group, key=lambda j: (-j.published_at.timestamp(), j.uid))
        canonical = ordered[0]
        countries: list[str] = [canonical.country, *canonical.additional_countries]
        for other in ordered[1:]:
            countries += [other.country, *other.additional_countries]
        countries = list(dict.fromkeys(countries))
        workplace = max((j.workplace_type for j in ordered), key=lambda w: _WORKPLACE_RANK[w])
        salary_job = next((j for j in ordered if j.salary_range), None)
        evidence = {j.visa_evidence for j in ordered}
        visa = next((v for v in ("not_offered", "offered") if v in evidence), "unknown")
        relocation = {j.relocation_support for j in ordered}
        relocation_support = (
            False if False in relocation else (True if True in relocation else None)
        )
        verified = any(j.language_check == "description_verified" for j in ordered)
        result.append(
            NormalizedJob.model_validate(
                {
                    **canonical.model_dump(),
                    "additional_countries": countries[1:],
                    "workplace_type": workplace,
                    "salary_range": salary_job.salary_range if salary_job else None,
                    "salary_source": salary_job.salary_source if salary_job else None,
                    "visa_evidence": visa,  # explicit "no sponsorship" anywhere wins
                    "relocation_support": relocation_support,
                    "language_check": "description_verified" if verified else "title_only",
                    "tech_tags": canonical.tech_tags
                    or next((j.tech_tags for j in ordered if j.tech_tags), []),
                    "employment_type": canonical.employment_type
                    or next((j.employment_type for j in ordered if j.employment_type), None),
                    "location_raw": _merge_locations([j.location_raw for j in ordered]),
                }
            )
        )
    return result, merged_away
