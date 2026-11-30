from datetime import UTC, datetime, timedelta, timezone
from typing import get_args

import pytest
from pydantic import ValidationError

from job_tracker.models import CompanyConfig, CompanySyncHealth, NormalizedJob, RoleCategory


def company_payload(**overrides):
    data = {
        "slug": "acme-ai",
        "name": "Acme AI",
        "website": "https://acme.example",
        "ats_provider": "greenhouse",
        "ats_token": "acmeai",
        "hq_country": "Germany",
    }
    data.update(overrides)
    return data


def job_payload(**overrides):
    data = {
        "uid": "acme-ai:12345",
        "company_slug": "acme-ai",
        "company_name": "Acme AI",
        "title": "Senior ML Engineer",
        "role_category": "AI / ML",
        "country": "Germany",
        "location_raw": "Berlin, Germany",
        "url": "https://boards.greenhouse.io/acmeai/jobs/12345",
        "published_at": datetime(2026, 11, 1, 9, 30, tzinfo=UTC),
        "ats_provider": "greenhouse",
    }
    data.update(overrides)
    return data


def health_payload(**overrides):
    data = {
        "company_slug": "acme-ai",
        "ats_provider": "lever",
        "status": "ok",
        "checked_at": datetime(2026, 11, 30, 6, 0, tzinfo=UTC),
    }
    data.update(overrides)
    return data


# --- CompanyConfig -------------------------------------------------------------------------


def test_company_valid_with_defaults():
    company = CompanyConfig.model_validate(company_payload())
    assert company.slug == "acme-ai"
    assert str(company.website) == "https://acme.example/"
    assert company.ats_region == "us"
    assert company.personio_tld == "de"
    assert company.visa_sponsorship == "unknown"
    assert company.visa_notes is None
    assert company.english_friendly is True
    assert company.tags == []


def test_company_strips_whitespace():
    company = CompanyConfig.model_validate(company_payload(name="  Acme AI  "))
    assert company.name == "Acme AI"


@pytest.mark.parametrize(
    "bad_slug",
    ["Acme", "acme_ai", "acme ai", "-acme", "acme-", "acme--ai", "", "acmé", "acme.ai"],
)
def test_company_rejects_invalid_slug(bad_slug):
    with pytest.raises(ValidationError):
        CompanyConfig.model_validate(company_payload(slug=bad_slug))


@pytest.mark.parametrize("good_slug", ["a", "n26", "acme-ai", "x-1-y"])
def test_company_accepts_valid_slug(good_slug):
    assert CompanyConfig.model_validate(company_payload(slug=good_slug)).slug == good_slug


def test_company_rejects_extra_field():
    with pytest.raises(ValidationError, match="extra"):
        CompanyConfig.model_validate(company_payload(unexpected="x"))


def test_company_rejects_unsupported_country():
    with pytest.raises(ValidationError):
        CompanyConfig.model_validate(company_payload(hq_country="United States"))


def test_company_rejects_unknown_provider():
    with pytest.raises(ValidationError):
        CompanyConfig.model_validate(company_payload(ats_provider="workday"))


@pytest.mark.parametrize("field", ["name", "ats_token"])
def test_company_rejects_empty_required_strings(field):
    with pytest.raises(ValidationError):
        CompanyConfig.model_validate(company_payload(**{field: "   "}))


def test_company_rejects_invalid_website():
    with pytest.raises(ValidationError):
        CompanyConfig.model_validate(company_payload(website="not a url"))


def test_company_tags_dedup_case_insensitive_preserves_order():
    company = CompanyConfig.model_validate(
        company_payload(tags=[" AI ", "fintech", "ai", "", "   ", "FinTech", "Remote"])
    )
    assert company.tags == ["AI", "fintech", "Remote"]


# --- NormalizedJob -------------------------------------------------------------------------


def test_job_valid_with_defaults():
    job = NormalizedJob.model_validate(job_payload())
    assert job.seniority == "Unspecified"
    assert job.workplace_type == "Unknown"
    assert job.visa_sponsorship == "unknown"
    assert job.salary_range is None
    assert job.date_precision == "published"
    assert job.additional_countries == []
    assert job.published_at.tzinfo is UTC


def test_job_rejects_extra_field():
    with pytest.raises(ValidationError, match="extra"):
        NormalizedJob.model_validate(job_payload(department="R&D"))


def test_job_rejects_unsupported_country():
    with pytest.raises(ValidationError):
        NormalizedJob.model_validate(job_payload(country="Narnia"))


def test_job_rejects_unsupported_additional_country():
    with pytest.raises(ValidationError):
        NormalizedJob.model_validate(job_payload(additional_countries=["Canada"]))


def test_job_rejects_invalid_role_category():
    with pytest.raises(ValidationError):
        NormalizedJob.model_validate(job_payload(role_category="Sales"))


def test_job_rejects_naive_datetime():
    with pytest.raises(ValidationError, match="timezone-aware"):
        NormalizedJob.model_validate(job_payload(published_at=datetime(2026, 11, 1, 9, 30)))


def test_job_rejects_naive_iso_string():
    with pytest.raises(ValidationError, match="timezone-aware"):
        NormalizedJob.model_validate(job_payload(published_at="2026-11-01T09:30:00"))


def test_job_converts_non_utc_to_utc():
    cet = timezone(timedelta(hours=1))
    job = NormalizedJob.model_validate(
        job_payload(published_at=datetime(2026, 11, 1, 10, 30, tzinfo=cet))
    )
    assert job.published_at == datetime(2026, 11, 1, 9, 30, tzinfo=UTC)
    assert job.published_at.utcoffset() == timedelta(0)
    assert job.published_at.tzinfo is UTC


def test_job_converts_iso_string_with_offset_to_utc():
    job = NormalizedJob.model_validate(job_payload(published_at="2026-11-01T12:00:00+02:00"))
    assert job.published_at == datetime(2026, 11, 1, 10, 0, tzinfo=UTC)
    assert job.published_at.tzinfo is UTC


def test_job_additional_countries_dedup_and_primary_removed():
    job = NormalizedJob.model_validate(
        job_payload(
            country="Germany",
            additional_countries=["Netherlands", "Germany", "Netherlands", "Spain", "Germany"],
        )
    )
    assert job.additional_countries == ["Netherlands", "Spain"]


# --- CompanySyncHealth ---------------------------------------------------------------------


def test_health_valid_with_defaults():
    health = CompanySyncHealth.model_validate(health_payload())
    assert health.http_status is None
    assert health.raw_jobs_count == 0
    assert health.kept_jobs_count == 0
    assert health.error_message is None


def test_health_error_instance():
    health = CompanySyncHealth.model_validate(
        health_payload(status="error", http_status=404, error_message="board not found")
    )
    assert health.status == "error"
    assert health.http_status == 404


def test_health_rejects_negative_counts():
    with pytest.raises(ValidationError):
        CompanySyncHealth.model_validate(health_payload(raw_jobs_count=-1))
    with pytest.raises(ValidationError):
        CompanySyncHealth.model_validate(health_payload(kept_jobs_count=-1))


def test_health_rejects_invalid_status():
    with pytest.raises(ValidationError):
        CompanySyncHealth.model_validate(health_payload(status="partial"))


def test_health_rejects_extra_field():
    with pytest.raises(ValidationError, match="extra"):
        CompanySyncHealth.model_validate(health_payload(retries=3))


def test_health_rejects_naive_datetime():
    with pytest.raises(ValidationError, match="timezone-aware"):
        CompanySyncHealth.model_validate(health_payload(checked_at=datetime(2026, 11, 30, 6)))


def test_health_converts_non_utc_to_utc():
    ist = timezone(timedelta(hours=5, minutes=30))
    health = CompanySyncHealth.model_validate(
        health_payload(checked_at=datetime(2026, 11, 30, 11, 30, tzinfo=ist))
    )
    assert health.checked_at == datetime(2026, 11, 30, 6, 0, tzinfo=UTC)
    assert health.checked_at.tzinfo is UTC


def test_role_category_includes_software_engineering():
    job = NormalizedJob.model_validate(job_payload(role_category="Software Engineering"))
    assert job.role_category == "Software Engineering"
    assert "Software Engineering" in get_args(RoleCategory)
    assert get_args(RoleCategory).index("Software Engineering") < get_args(RoleCategory).index(
        "Other Tech"
    )
