"""Strict Pydantic v2 data models for companies, normalized jobs, and sync health."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, ValidationInfo, field_validator

ATSProvider = Literal["greenhouse", "lever", "ashby", "smartrecruiters", "personio"]
ATSRegion = Literal["eu", "us"]
PersonioTLD = Literal["de", "com"]
VisaStatus = Literal["confirmed", "likely", "remote_only", "unknown"]
WorkplaceType = Literal["Remote", "Hybrid", "On-site", "Unknown"]
DatePrecision = Literal["published", "updated", "unknown"]
EmploymentType = Literal["full_time", "part_time", "contract", "internship"]
SalarySource = Literal["ats", "posting"]
VisaEvidence = Literal["offered", "not_offered", "unknown"]
LanguageCheck = Literal["description_verified", "title_only"]

RoleCategory = Literal[
    "AI / ML",
    "Backend",
    "Frontend",
    "Full-Stack",
    "Data",
    "DevOps / Cloud",
    "Mobile",
    "Embedded / Robotics",
    "Security",
    "QA / Test",
    "Engineering Management",
    "Software Engineering",
    "Other Tech",
]

SeniorityLevel = Literal[
    "Intern / Working Student",
    "Junior / New Grad",
    "Mid-Level",
    "Senior",
    "Staff / Principal / Lead",
    "Manager / Director",
    "Unspecified",
]

SupportedCountry = Literal[
    "Germany",
    "Netherlands",
    "United Kingdom",
    "Switzerland",
    "Austria",
    "France",
    "Ireland",
    "Sweden",
    "Denmark",
    "Norway",
    "Finland",
    "Iceland",
    "Spain",
    "Portugal",
    "Italy",
    "Belgium",
    "Luxembourg",
    "Poland",
    "Czechia",
    "Estonia",
    "Lithuania",
    "Latvia",
    "Hungary",
    "Romania",
    "Croatia",
    "Slovakia",
    "Slovenia",
    "Greece",
    "Bulgaria",
    "Remote (Europe)",
    "Remote (Global)",
]

SLUG_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"

NonEmptyStr = Annotated[str, Field(min_length=1)]
Slug = Annotated[str, Field(pattern=SLUG_PATTERN)]


def _ensure_utc(value: datetime) -> datetime:
    """Reject naive datetimes; normalize aware datetimes to UTC."""
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        raise ValueError("datetime must be timezone-aware (naive datetimes are not allowed)")
    return value.astimezone(UTC)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CompanyConfig(_StrictModel):
    """A company entry in the registry (one JSON file per company)."""

    slug: Slug
    name: NonEmptyStr
    website: HttpUrl
    ats_provider: ATSProvider
    ats_token: NonEmptyStr
    ats_region: ATSRegion = "us"
    personio_tld: PersonioTLD = "de"
    hq_country: SupportedCountry
    visa_sponsorship: VisaStatus = "unknown"
    visa_notes: str | None = None
    english_friendly: bool = True
    tags: list[str] = Field(default_factory=list)

    @field_validator("tags")
    @classmethod
    def _normalize_tags(cls, value: list[str]) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for raw in value:
            tag = raw.strip()
            if not tag:
                continue
            key = tag.casefold()
            if key in seen:
                continue
            seen.add(key)
            result.append(tag)
        return result


class NormalizedJob(_StrictModel):
    """A single job posting normalized across all ATS providers."""

    uid: NonEmptyStr
    company_slug: NonEmptyStr
    company_name: NonEmptyStr
    title: NonEmptyStr
    role_category: RoleCategory
    seniority: SeniorityLevel = "Unspecified"
    country: SupportedCountry
    additional_countries: list[SupportedCountry] = Field(default_factory=list)
    location_raw: NonEmptyStr
    workplace_type: WorkplaceType = "Unknown"
    visa_sponsorship: VisaStatus = "unknown"
    salary_range: str | None = None
    url: HttpUrl
    published_at: datetime
    date_precision: DatePrecision = "published"
    ats_provider: ATSProvider
    # Posting X-Ray (derived facts only; never description text). Defaults keep older
    # jobs.json files valid.
    salary_source: SalarySource | None = None
    visa_evidence: VisaEvidence = "unknown"
    relocation_support: bool | None = None
    language_check: LanguageCheck = "title_only"
    tech_tags: list[str] = Field(default_factory=list, max_length=8)
    employment_type: EmploymentType | None = None

    @field_validator("published_at")
    @classmethod
    def _published_at_utc(cls, value: datetime) -> datetime:
        return _ensure_utc(value)

    @field_validator("additional_countries")
    @classmethod
    def _dedupe_additional_countries(
        cls, value: list[SupportedCountry], info: ValidationInfo
    ) -> list[SupportedCountry]:
        # `country` is declared before `additional_countries`, so it is already
        # validated and present in info.data (unless it failed validation).
        primary = info.data.get("country")
        seen: set[str] = {primary} if primary else set()
        deduped: list[SupportedCountry] = []
        for country in value:
            if country in seen:
                continue
            seen.add(country)
            deduped.append(country)
        return deduped


class RawATSJob(_StrictModel):
    """A job posting as fetched from an ATS, before filtering/normalization (Phase 3)."""

    ats_job_id: NonEmptyStr
    company_slug: NonEmptyStr
    company_name: NonEmptyStr
    ats_provider: ATSProvider
    title: NonEmptyStr
    location_raw: str = "Unknown"
    additional_locations: list[str] = Field(default_factory=list)
    department: str | None = None
    team: str | None = None
    workplace_hint: str | None = None
    seniority_hint: str | None = None
    salary_hint: str | None = None
    url: HttpUrl
    published_at: datetime | None = None
    date_precision: DatePrecision = "unknown"
    employment_type: EmploymentType | None = None
    # In-memory only (used by the language gate). Never persisted: NormalizedJob has no
    # such field, and debug dumps exclude it.
    description_plain: str | None = Field(default=None, repr=False)

    @field_validator("published_at")
    @classmethod
    def _published_at_utc(cls, value: datetime | None) -> datetime | None:
        return None if value is None else _ensure_utc(value)


class CompanySyncHealth(_StrictModel):
    """Result of syncing one company's ATS board."""

    company_slug: NonEmptyStr
    ats_provider: ATSProvider
    status: Literal["ok", "error"]
    http_status: int | None = None
    raw_jobs_count: int = Field(default=0, ge=0)
    kept_jobs_count: int = Field(default=0, ge=0)
    error_message: str | None = None
    checked_at: datetime

    @field_validator("checked_at")
    @classmethod
    def _checked_at_utc(cls, value: datetime) -> datetime:
        return _ensure_utc(value)
