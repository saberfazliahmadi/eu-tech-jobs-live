"""Lever Postings API fetcher (US and EU instances).

Docs: https://github.com/lever/postings-api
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
    epoch_ms_to_utc,
    html_to_text,
    join_text,
    normalize_employment_type,
    unique_strings,
)
from job_tracker.models import CompanyConfig, RawATSJob

LEVER_HOSTS = {"us": "https://api.lever.co", "eu": "https://api.eu.lever.co"}

_INTERVALS = {
    "per-year-salary": "per year",
    "per-month-salary": "per month",
    "per-week-salary": "per week",
    "per-day-wage": "per day",
    "per-hour-wage": "per hour",
    "one-time": "one-time",
}


def _format_amount(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return f"{value:,.0f}"


def format_salary_range(salary: Any) -> str | None:
    """Format Lever's ``salaryRange`` object, e.g. ``EUR 60,000 - 80,000 per year``."""
    if not isinstance(salary, dict):
        return None
    low = _format_amount(salary.get("min"))
    high = _format_amount(salary.get("max"))
    if low is None and high is None:
        return None
    if low and high:
        amount = low if low == high else f"{low} - {high}"
    else:
        amount = low or high
    currency = clean_str(salary.get("currency"))
    interval_raw = clean_str(salary.get("interval"))
    interval = _INTERVALS.get(interval_raw or "", interval_raw)
    return " ".join(part for part in (currency, amount, interval) if part)


def _description(item: dict[str, Any]) -> str | None:
    """descriptionPlain + requirement lists (HTML) + additionalPlain, as already returned."""
    lists = []
    for entry in item.get("lists") or []:
        if isinstance(entry, dict):
            lists.append(
                join_text(clean_str(entry.get("text")), html_to_text(entry.get("content")))
            )
    return join_text(
        item.get("descriptionPlain") if isinstance(item.get("descriptionPlain"), str) else None,
        *lists,
        item.get("additionalPlain") if isinstance(item.get("additionalPlain"), str) else None,
    )


class LeverFetcher(BaseATSFetcher):
    provider = "lever"

    def board_url(self, company: CompanyConfig) -> str:
        return f"{LEVER_HOSTS[company.ats_region]}/v0/postings/{company.ats_token}"

    async def _fetch_board(self, client: httpx.AsyncClient, company: CompanyConfig) -> ParsedBoard:
        response = await self._get(client, self.board_url(company), params={"mode": "json"})
        jobs, raw_count, skipped = self.parse_payload(decode_json(response), company)
        return ParsedBoard(jobs, raw_count, response.status_code, skipped)

    def parse_payload(
        self, payload: Any, company: CompanyConfig
    ) -> tuple[list[RawATSJob], int, int]:
        if not isinstance(payload, list):
            raise PayloadError("expected a JSON array of postings")

        def build(item: dict[str, Any]) -> RawATSJob:
            categories = item.get("categories") or {}
            location = clean_str(categories.get("location")) or "Unknown"
            all_locations = categories.get("allLocations") or []
            workplace = clean_str(item.get("workplaceType"))
            if workplace and workplace.lower() == "unspecified":
                workplace = None
            published = epoch_ms_to_utc(item.get("createdAt"))
            return RawATSJob(
                ats_job_id=str(item["id"]),
                company_slug=company.slug,
                company_name=company.name,
                ats_provider=self.provider,
                title=item["text"],
                location_raw=location,
                additional_locations=unique_strings(all_locations, exclude=[location]),
                department=clean_str(categories.get("department")),
                team=clean_str(categories.get("team")),
                workplace_hint=workplace,
                salary_hint=format_salary_range(item.get("salaryRange")),
                url=item["hostedUrl"],
                published_at=published,
                date_precision="published" if published else "unknown",
                description_plain=_description(item),
                employment_type=normalize_employment_type(categories.get("commitment")),
            )

        jobs, skipped = self._parse_items(payload, build)
        return jobs, len(payload), skipped
