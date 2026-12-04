"""SmartRecruiters public Posting API fetcher (paginated).

Docs: https://developers.smartrecruiters.com/docs/posting-api
"""

from __future__ import annotations

from typing import Any

import httpx

from job_tracker.fetchers.base import (
    BaseATSFetcher,
    ParsedBoard,
    PayloadError,
    clean_str,
    decode_json,
    normalize_employment_type,
    parse_iso_datetime,
)
from job_tracker.models import CompanyConfig, RawATSJob

PAGE_SIZE = 100
MAX_PAGES = 10


def _location_raw(location: dict[str, Any]) -> str:
    full = clean_str(location.get("fullLocation"))
    if full:
        # SmartRecruiters often emits empty components, e.g. "Hyderabad, , India".
        parts = [p.strip() for p in full.split(",")]
        joined = ", ".join(p for p in parts if p)
        if joined:
            return joined
    parts = [
        clean_str(location.get("city")),
        clean_str(location.get("region")),
        (clean_str(location.get("country")) or "").upper() or None,
    ]
    return ", ".join(p for p in parts if p) or "Unknown"


def _workplace_hint(location: dict[str, Any]) -> str | None:
    if location.get("remote") is True:
        return "remote"
    if location.get("hybrid") is True:
        return "hybrid"
    if location.get("remote") is False and location.get("hybrid") is False:
        return "onsite"
    return None


def _employment(value: Any) -> str | None:
    if not isinstance(value, dict):
        return None
    return normalize_employment_type(value.get("id"), value.get("label"))


def _label(value: Any) -> str | None:
    return clean_str(value.get("label")) if isinstance(value, dict) else None


class SmartRecruitersFetcher(BaseATSFetcher):
    provider = "smartrecruiters"
    page_size = PAGE_SIZE
    max_pages = MAX_PAGES

    def board_url(self, company: CompanyConfig) -> str:
        return f"https://api.smartrecruiters.com/v1/companies/{company.ats_token}/postings"

    async def _fetch_board(self, client: httpx.AsyncClient, company: CompanyConfig) -> ParsedBoard:
        items: list[Any] = []
        offset = 0
        status = 200
        total: Any = None
        for _ in range(self.max_pages):
            response = await self._get(
                client, self.board_url(company), params={"limit": self.page_size, "offset": offset}
            )
            status = response.status_code
            payload = decode_json(response)
            if not isinstance(payload, dict) or not isinstance(payload.get("content"), list):
                raise PayloadError("expected an object with a 'content' array")
            page = payload["content"]
            items.extend(page)
            total = payload.get("totalFound")
            offset += len(page)
            if not page or not isinstance(total, int) or offset >= total:
                break

        note = None
        if isinstance(total, int) and offset < total:
            note = f"truncated at {self.max_pages} pages ({offset} of {total} postings)"
        jobs, skipped = self._parse_items(items, lambda item: self._build(item, company))
        return ParsedBoard(jobs, len(items), status, skipped, note)

    def _build(self, item: dict[str, Any], company: CompanyConfig) -> RawATSJob:
        location = item.get("location") if isinstance(item.get("location"), dict) else {}
        job_id = str(item["id"])
        url = clean_str(item.get("postingUrl")) or (
            f"https://jobs.smartrecruiters.com/{company.ats_token}/{job_id}"
        )
        published = parse_iso_datetime(item.get("releasedDate"))
        return RawATSJob(
            ats_job_id=job_id,
            company_slug=company.slug,
            company_name=company.name,
            ats_provider=self.provider,
            title=item["name"],
            location_raw=_location_raw(location),
            department=_label(item.get("department")),
            team=_label(item.get("function")),
            workplace_hint=_workplace_hint(location),
            seniority_hint=_label(item.get("experienceLevel")),
            employment_type=_employment(item.get("typeOfEmployment")),
            url=url,
            published_at=published,
            date_precision="published" if published else "unknown",
        )
