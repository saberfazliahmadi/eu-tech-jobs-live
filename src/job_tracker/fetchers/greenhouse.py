"""Greenhouse Job Board API fetcher.

Docs: https://developers.greenhouse.io/job-board.html
"""

from __future__ import annotations

import re
from typing import Any

import httpx

from job_tracker.fetchers.base import (
    BaseATSFetcher,
    ParsedBoard,
    PayloadError,
    clean_str,
    decode_json,
    html_to_text,
    parse_iso_datetime,
    unique_strings,
)
from job_tracker.models import CompanyConfig, RawATSJob

_WORKPLACE_FIELD = re.compile(r"workplace|remote|location\s*type|work\s*model", re.IGNORECASE)
# Field names like "Remote Eligible Countries" hold country lists, not a work model, so the
# value itself must also carry a workplace signal.
_WORKPLACE_VALUE = re.compile(r"remote|hybrid|on[\s-]?site|in[\s-]?office|office", re.IGNORECASE)


def _metadata_workplace(metadata: Any) -> str | None:
    """Pick a remote/hybrid/onsite signal out of Greenhouse custom metadata, if any."""
    if not isinstance(metadata, list):
        return None
    for entry in metadata:
        if not isinstance(entry, dict):
            continue
        name = clean_str(entry.get("name"))
        if not name or not _WORKPLACE_FIELD.search(name):
            continue
        value = entry.get("value")
        if isinstance(value, list):
            value = ", ".join(str(v) for v in value if v)
        if isinstance(value, bool):
            # e.g. {"name": "Remote", "value": true}
            value = f"{name}: {'yes' if value else 'no'}"
        hint = clean_str(value)
        if hint and _WORKPLACE_VALUE.search(hint):
            return hint
    return None


class GreenhouseFetcher(BaseATSFetcher):
    provider = "greenhouse"

    def board_url(self, company: CompanyConfig) -> str:
        return f"https://boards-api.greenhouse.io/v1/boards/{company.ats_token}/jobs"

    async def _fetch_board(self, client: httpx.AsyncClient, company: CompanyConfig) -> ParsedBoard:
        # content=true is required for departments/offices; descriptions are discarded.
        response = await self._get(client, self.board_url(company), params={"content": "true"})
        jobs, raw_count, skipped = self.parse_payload(decode_json(response), company)
        return ParsedBoard(jobs, raw_count, response.status_code, skipped)

    def parse_payload(
        self, payload: Any, company: CompanyConfig
    ) -> tuple[list[RawATSJob], int, int]:
        if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
            raise PayloadError("expected an object with a 'jobs' array")
        items = payload["jobs"]

        def build(item: dict[str, Any]) -> RawATSJob:
            location = clean_str((item.get("location") or {}).get("name")) or "Unknown"
            offices = [o.get("name") for o in item.get("offices") or [] if isinstance(o, dict)]
            departments = unique_strings(
                d.get("name") for d in item.get("departments") or [] if isinstance(d, dict)
            )
            published = parse_iso_datetime(item.get("first_published"))
            precision = "published"
            if published is None:
                published = parse_iso_datetime(item.get("updated_at"))
                precision = "updated" if published else "unknown"
            return RawATSJob(
                ats_job_id=str(item["id"]),
                company_slug=company.slug,
                company_name=company.name,
                ats_provider=self.provider,
                title=item["title"],
                location_raw=location,
                additional_locations=unique_strings(offices, exclude=[location]),
                department=departments[0] if departments else None,
                team=departments[1] if len(departments) > 1 else None,
                workplace_hint=_metadata_workplace(item.get("metadata")),
                url=item["absolute_url"],
                published_at=published,
                date_precision=precision,
                description_plain=html_to_text(item.get("content")),
            )

        jobs, skipped = self._parse_items(items, build)
        return jobs, len(items), skipped
