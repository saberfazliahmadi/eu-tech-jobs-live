"""Personio public XML job feed fetcher.

Feed: https://{company}.jobs.personio.{de|com}/xml?language=en
XML is parsed exclusively with ``defusedxml`` to guard against XML attacks.
"""

from __future__ import annotations

from typing import Any

import httpx
from defusedxml import ElementTree as SafeET

from job_tracker.fetchers.base import (
    BaseATSFetcher,
    ParsedBoard,
    PayloadError,
    clean_str,
    html_to_text,
    join_text,
    normalize_employment_type,
    parse_iso_datetime,
    unique_strings,
)
from job_tracker.models import CompanyConfig, RawATSJob

_SIMPLE_FIELDS = (
    "id", "name", "office", "department", "recruitingCategory", "seniority", "employmentType",
    "schedule",
)  # fmt: skip


def personio_base_url(company: CompanyConfig) -> str:
    return f"https://{company.ats_token}.jobs.personio.{company.personio_tld}"


def _position_to_dict(position: Any) -> dict[str, Any]:
    data: dict[str, Any] = {field: position.findtext(field) for field in _SIMPLE_FIELDS}
    data["createdAt"] = position.findtext("createdAt")
    data["description"] = join_text(
        *(html_to_text(v.text) for v in position.findall("jobDescriptions/jobDescription/value"))
    )
    data["additionalOffices"] = [
        office.text for office in position.findall("additionalOffices/office")
    ]
    return data


def _employment(employment_type: str | None, schedule: str | None) -> str | None:
    """Personio: employmentType (permanent/intern/trainee/freelance/temporary/working_student)
    wins over schedule (full-time/part-time) except for permanent roles."""
    special = normalize_employment_type(employment_type)
    if special and special != "full_time":
        return special
    return normalize_employment_type(schedule) or special


class PersonioFetcher(BaseATSFetcher):
    provider = "personio"

    def board_url(self, company: CompanyConfig) -> str:
        return f"{personio_base_url(company)}/xml"

    async def _fetch_board(self, client: httpx.AsyncClient, company: CompanyConfig) -> ParsedBoard:
        response = await self._get(
            client,
            self.board_url(company),
            params={"language": "en"},
            accept="application/xml, text/xml",
        )
        jobs, raw_count, skipped = self.parse_payload(response.content, company)
        return ParsedBoard(jobs, raw_count, response.status_code, skipped)

    def parse_payload(
        self, payload: bytes, company: CompanyConfig
    ) -> tuple[list[RawATSJob], int, int]:
        root = SafeET.fromstring(payload)
        if root.tag != "workzag-jobs":
            raise PayloadError(f"unexpected XML root element <{root.tag}>")
        items = [_position_to_dict(p) for p in root.findall("position")]
        base = personio_base_url(company)

        def build(item: dict[str, Any]) -> RawATSJob:
            job_id = clean_str(item["id"])
            if job_id is None:
                raise ValueError("missing <id>")
            office = clean_str(item["office"]) or "Unknown"
            published = parse_iso_datetime(item["createdAt"])
            return RawATSJob(
                ats_job_id=job_id,
                company_slug=company.slug,
                company_name=company.name,
                ats_provider=self.provider,
                title=clean_str(item["name"]) or "",
                location_raw=office,
                additional_locations=unique_strings(item["additionalOffices"], exclude=[office]),
                department=clean_str(item["department"]),
                team=clean_str(item["recruitingCategory"]),
                seniority_hint=clean_str(item["seniority"]),
                url=f"{base}/job/{job_id}",
                published_at=published,
                date_precision="published" if published else "unknown",
                description_plain=item["description"],
                employment_type=_employment(item["employmentType"], item["schedule"]),
            )

        jobs, skipped = self._parse_items(items, build)
        return jobs, len(items), skipped
