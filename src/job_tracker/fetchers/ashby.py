"""Ashby public Job Posting API fetcher.

Docs: https://developers.ashbyhq.com/docs/public-job-posting-api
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
    html_to_text,
    normalize_employment_type,
    parse_iso_datetime,
    unique_strings,
)
from job_tracker.models import CompanyConfig, RawATSJob


def _secondary_locations(value: Any) -> list[Any]:
    names: list[Any] = []
    for entry in value or []:
        if isinstance(entry, dict):
            names.append(entry.get("location"))
        else:
            names.append(entry)
    return names


def _workplace_hint(item: dict[str, Any]) -> str | None:
    workplace = clean_str(item.get("workplaceType"))
    if workplace:
        return workplace
    if item.get("isRemote") is True:
        return "Remote"
    return None


def _salary_hint(item: dict[str, Any]) -> str | None:
    compensation = item.get("compensation")
    if not isinstance(compensation, dict):
        return None
    return clean_str(compensation.get("compensationTierSummary")) or clean_str(
        compensation.get("scrapeableCompensationSalarySummary")
    )


def _description(item: dict[str, Any]) -> str | None:
    plain = item.get("descriptionPlain")
    if isinstance(plain, str) and plain.strip():
        return plain.strip()
    return html_to_text(item.get("descriptionHtml"))


class AshbyFetcher(BaseATSFetcher):
    provider = "ashby"

    def board_url(self, company: CompanyConfig) -> str:
        return f"https://api.ashbyhq.com/posting-api/job-board/{company.ats_token}"

    async def _fetch_board(self, client: httpx.AsyncClient, company: CompanyConfig) -> ParsedBoard:
        response = await self._get(
            client, self.board_url(company), params={"includeCompensation": "true"}
        )
        jobs, raw_count, skipped = self.parse_payload(decode_json(response), company)
        return ParsedBoard(jobs, raw_count, response.status_code, skipped)

    def parse_payload(
        self, payload: Any, company: CompanyConfig
    ) -> tuple[list[RawATSJob], int, int]:
        if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
            raise PayloadError("expected an object with a 'jobs' array")
        items = payload["jobs"]

        def build(item: dict[str, Any]) -> RawATSJob | None:
            if item.get("isListed") is False:
                return None
            location = clean_str(item.get("location")) or "Unknown"
            published = parse_iso_datetime(item.get("publishedAt"))
            return RawATSJob(
                ats_job_id=str(item["id"]),
                company_slug=company.slug,
                company_name=company.name,
                ats_provider=self.provider,
                title=item["title"],
                location_raw=location,
                additional_locations=unique_strings(
                    _secondary_locations(item.get("secondaryLocations")), exclude=[location]
                ),
                department=clean_str(item.get("department")),
                team=clean_str(item.get("team")),
                workplace_hint=_workplace_hint(item),
                salary_hint=_salary_hint(item),
                url=item["jobUrl"],
                published_at=published,
                date_precision="published" if published else "unknown",
                description_plain=_description(item),
                employment_type=normalize_employment_type(item.get("employmentType")),
            )

        jobs, skipped = self._parse_items(items, build)
        return jobs, len(items), skipped
