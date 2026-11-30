"""Offline tests for the ATS fetchers, using httpx.MockTransport (no network)."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from job_tracker.fetchers import (
    FETCHER_REGISTRY,
    AshbyFetcher,
    GreenhouseFetcher,
    LeverFetcher,
    PersonioFetcher,
    SmartRecruitersFetcher,
    fetch_all_companies,
)
from job_tracker.fetchers.base import USER_AGENT, FetchError, request_with_retry
from job_tracker.fetchers.lever import format_salary_range
from job_tracker.models import CompanyConfig

FIXTURES = Path(__file__).parent / "fixtures"
Handler = Callable[[httpx.Request], httpx.Response]


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def fixture_json(name: str) -> Any:
    return json.loads(fixture_bytes(name))


def make_company(provider: str, token: str = "acme", **overrides: Any) -> CompanyConfig:
    data: dict[str, Any] = {
        "slug": "acme",
        "name": "Acme",
        "website": "https://acme.example",
        "ats_provider": provider,
        "ats_token": token,
        "hq_country": "Germany",
    }
    data.update(overrides)
    return CompanyConfig.model_validate(data)


def mock_client(handler: Handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True)


def no_backoff(cls: type) -> Any:
    return cls(backoff_base=0.0)


class Recorder:
    """MockTransport handler that records requests and replays canned responses."""

    def __init__(self, responder: Handler) -> None:
        self.responder = responder
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.responder(request)


# --- Greenhouse ----------------------------------------------------------------------------


async def test_greenhouse_happy_path():
    rec = Recorder(lambda r: httpx.Response(200, json=fixture_json("greenhouse_sample.json")))
    async with mock_client(rec) as client:
        result = await no_backoff(GreenhouseFetcher).fetch(client, make_company("greenhouse"))

    request = rec.requests[0]
    assert request.url.host == "boards-api.greenhouse.io"
    assert request.url.path == "/v1/boards/acme/jobs"
    assert request.url.params["content"] == "true"
    assert request.headers["User-Agent"] == USER_AGENT

    health = result.health
    assert health.status == "ok"
    assert health.http_status == 200
    assert health.raw_jobs_count == 4
    assert health.kept_jobs_count == 3
    assert health.error_message == "skipped 1 malformed posting(s)"

    first, second, third = result.jobs
    assert first.ats_job_id == "4001"
    assert first.title == "Senior Machine Learning Engineer"
    assert first.location_raw == "Berlin, Germany"
    assert first.additional_locations == ["Munich, Germany"]
    assert first.department == "Engineering"
    assert first.team == "Machine Learning"
    assert first.workplace_hint == "Hybrid"
    assert first.published_at == datetime(2026, 11, 18, 9, 0, tzinfo=UTC)
    assert first.date_precision == "published"
    assert str(first.url) == "https://job-boards.greenhouse.io/acmeai/jobs/4001"

    assert second.title == "Backend Engineer (Go)"
    assert second.date_precision == "updated"
    assert second.published_at == datetime(2026, 11, 25, 12, 0, tzinfo=UTC)

    assert third.location_raw == "Unknown"
    assert third.published_at is None
    assert third.date_precision == "unknown"


# --- Lever ---------------------------------------------------------------------------------


@pytest.mark.parametrize(("region", "host"), [("us", "api.lever.co"), ("eu", "api.eu.lever.co")])
async def test_lever_region_routing(region: str, host: str):
    rec = Recorder(lambda r: httpx.Response(200, json=fixture_json("lever_sample.json")))
    async with mock_client(rec) as client:
        result = await no_backoff(LeverFetcher).fetch(
            client, make_company("lever", ats_region=region)
        )
    request = rec.requests[0]
    assert request.url.host == host
    assert request.url.path == "/v0/postings/acme"
    assert request.url.params["mode"] == "json"
    assert result.health.status == "ok"


async def test_lever_happy_path():
    rec = Recorder(lambda r: httpx.Response(200, json=fixture_json("lever_sample.json")))
    async with mock_client(rec) as client:
        result = await no_backoff(LeverFetcher).fetch(client, make_company("lever"))

    assert result.health.raw_jobs_count == 3
    assert result.health.kept_jobs_count == 2  # one posting has no title

    staff, analyst = result.jobs
    assert staff.title == "Staff Platform Engineer"
    assert staff.location_raw == "Amsterdam, The Netherlands"
    assert staff.additional_locations == ["Madrid, Spain", "Remote - Europe"]
    assert staff.department == "Engineering"
    assert staff.team == "Platform"
    assert staff.workplace_hint == "hybrid"
    assert staff.salary_hint == "EUR 90,000 - 120,000 per year"
    assert staff.published_at == datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
    assert staff.date_precision == "published"

    assert analyst.location_raw == "Paris 🇫🇷"
    assert analyst.workplace_hint is None  # "unspecified" is dropped
    assert analyst.salary_hint is None  # no min/max


@pytest.mark.parametrize(
    ("salary", "expected"),
    [
        (
            {"min": 50000, "max": 50000, "currency": "GBP", "interval": "per-year-salary"},
            "GBP 50,000 per year",
        ),
        ({"min": 40, "currency": "EUR", "interval": "per-hour-wage"}, "EUR 40 per hour"),
        ({"max": 70000}, "70,000"),
        ({"min": "lots"}, None),
        (None, None),
    ],
)
def test_lever_salary_formatting(salary: Any, expected: str | None):
    assert format_salary_range(salary) == expected


# --- Ashby ---------------------------------------------------------------------------------


async def test_ashby_happy_path_with_compensation():
    rec = Recorder(lambda r: httpx.Response(200, json=fixture_json("ashby_sample.json")))
    async with mock_client(rec) as client:
        result = await no_backoff(AshbyFetcher).fetch(client, make_company("ashby", "Acme"))

    request = rec.requests[0]
    assert request.url.host == "api.ashbyhq.com"
    assert request.url.path == "/posting-api/job-board/Acme"
    assert request.url.params["includeCompensation"] == "true"

    assert result.health.raw_jobs_count == 3
    assert result.health.kept_jobs_count == 2  # unlisted posting dropped
    assert result.health.error_message is None

    fullstack, research = result.jobs
    assert fullstack.location_raw == "Europe"
    assert fullstack.additional_locations == ["Berlin", "London"]
    assert fullstack.workplace_hint == "Remote"
    assert fullstack.salary_hint == "€80K – €110K • Offers Equity"
    assert fullstack.department == "Product"
    assert fullstack.team == "Engineering"
    assert fullstack.published_at == datetime(2026, 11, 1, 20, 13, 45, 158000, tzinfo=UTC)

    assert research.workplace_hint is None
    assert research.salary_hint == "€95K – €130K"  # falls back to scrapeable summary


# --- SmartRecruiters -----------------------------------------------------------------------


def smartrecruiters_pages() -> Handler:
    first = fixture_json("smartrecruiters_sample.json")
    second = {
        "offset": 2,
        "limit": 100,
        "totalFound": 3,
        "content": [
            {
                "id": "744000164246861",
                "name": "Frontend Engineer",
                "releasedDate": "2026-11-26T10:00:00Z",
                "location": {"city": "Lisbon", "country": "pt"},
            }
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params["offset"])
        return httpx.Response(200, json=first if offset == 0 else second)

    return handler


async def test_smartrecruiters_pagination_and_parsing():
    rec = Recorder(smartrecruiters_pages())
    async with mock_client(rec) as client:
        result = await no_backoff(SmartRecruitersFetcher).fetch(
            client, make_company("smartrecruiters", "AcmeGroup")
        )

    assert [r.url.params["offset"] for r in rec.requests] == ["0", "2"]
    assert all(r.url.params["limit"] == "100" for r in rec.requests)
    assert rec.requests[0].url.path == "/v1/companies/AcmeGroup/postings"
    assert result.health.raw_jobs_count == 3
    assert result.health.kept_jobs_count == 3
    assert result.health.error_message is None

    java, data, frontend = result.jobs
    assert java.location_raw == "Tallinn, Estonia"  # empty component removed
    assert java.workplace_hint == "hybrid"
    assert java.seniority_hint == "Mid-Senior Level"
    assert java.department == "Engineering"
    assert java.team == "Information Technology"
    assert str(java.url) == "https://jobs.smartrecruiters.com/AcmeGroup/744000164246859"
    assert java.published_at == datetime(2026, 11, 28, 8, 46, 19, 801000, tzinfo=UTC)

    assert data.location_raw == "Munich, BY, DE"
    assert data.workplace_hint == "remote"
    assert data.department is None  # empty department object
    assert str(data.url) == "https://careers.acme.example/jobs/744000164246860"

    assert frontend.location_raw == "Lisbon, PT"
    assert frontend.workplace_hint is None


async def test_smartrecruiters_page_cap():
    def endless(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params["offset"])
        item = {"id": str(offset), "name": f"Job {offset}", "location": {"city": "Berlin"}}
        return httpx.Response(200, json={"totalFound": 10**6, "content": [item]})

    fetcher = no_backoff(SmartRecruitersFetcher)
    fetcher.max_pages = 3
    rec = Recorder(endless)
    async with mock_client(rec) as client:
        result = await fetcher.fetch(client, make_company("smartrecruiters"))
    assert len(rec.requests) == 3
    assert result.health.status == "ok"
    assert result.health.raw_jobs_count == 3
    assert result.health.error_message == "truncated at 3 pages (3 of 1000000 postings)"


async def test_smartrecruiters_empty_board_is_ok_with_zero_jobs():
    rec = Recorder(lambda r: httpx.Response(200, json={"totalFound": 0, "content": []}))
    async with mock_client(rec) as client:
        result = await no_backoff(SmartRecruitersFetcher).fetch(
            client, make_company("smartrecruiters")
        )
    assert len(rec.requests) == 1
    assert result.health.status == "ok"
    assert result.health.raw_jobs_count == 0


# --- Personio ------------------------------------------------------------------------------


@pytest.mark.parametrize("tld", ["de", "com"])
async def test_personio_tld_routing_and_parsing(tld: str):
    rec = Recorder(
        lambda r: httpx.Response(
            200,
            content=fixture_bytes("personio_sample.xml"),
            headers={"Content-Type": "text/xml"},
        )
    )
    async with mock_client(rec) as client:
        result = await no_backoff(PersonioFetcher).fetch(
            client, make_company("personio", personio_tld=tld)
        )

    request = rec.requests[0]
    assert request.url.host == f"acme.jobs.personio.{tld}"
    assert request.url.path == "/xml"
    assert request.url.params["language"] == "en"

    assert result.health.status == "ok"
    assert result.health.raw_jobs_count == 3
    assert result.health.kept_jobs_count == 2

    robotics, student = result.jobs
    assert robotics.ats_job_id == "1234567"
    assert robotics.title == "Senior Robotics Software Engineer (f/m/d)"
    assert robotics.location_raw == "München"
    assert robotics.additional_locations == ["Berlin", "Remote"]
    assert robotics.department == "Engineering"
    assert robotics.team == "Robotics Software"
    assert robotics.seniority_hint == "experienced"
    assert robotics.published_at == datetime(2026, 11, 15, 9, 30, tzinfo=UTC)
    assert str(robotics.url) == f"https://acme.jobs.personio.{tld}/job/1234567"

    assert student.published_at == datetime(2026, 11, 29, 13, 0, tzinfo=UTC)
    assert student.seniority_hint == "student"


async def test_personio_uses_defusedxml(monkeypatch: pytest.MonkeyPatch):
    import job_tracker.fetchers.personio as personio_module

    calls: list[bytes] = []
    original = personio_module.SafeET.fromstring

    def spy(data: bytes) -> Any:
        calls.append(data)
        return original(data)

    monkeypatch.setattr(personio_module.SafeET, "fromstring", spy)
    assert personio_module.SafeET.__name__ == "defusedxml.ElementTree"

    rec = Recorder(lambda r: httpx.Response(200, content=fixture_bytes("personio_sample.xml")))
    async with mock_client(rec) as client:
        result = await no_backoff(PersonioFetcher).fetch(client, make_company("personio"))
    assert result.health.status == "ok"
    assert len(calls) == 1


async def test_personio_rejects_entity_expansion():
    bomb = (
        b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol">'
        b'<!ENTITY lol2 "&lol;&lol;&lol;&lol;">]><workzag-jobs><position><id>1</id>'
        b"<name>&lol2;</name></position></workzag-jobs>"
    )
    rec = Recorder(lambda r: httpx.Response(200, content=bomb))
    async with mock_client(rec) as client:
        result = await no_backoff(PersonioFetcher).fetch(client, make_company("personio"))
    assert result.health.status == "error"
    assert result.jobs == []


async def test_personio_html_instead_of_xml_is_error():
    html = b"<!DOCTYPE html><html><body>Career page</body></html>"
    rec = Recorder(lambda r: httpx.Response(200, content=html))
    async with mock_client(rec) as client:
        result = await no_backoff(PersonioFetcher).fetch(client, make_company("personio"))
    assert result.health.status == "error"
    assert "payload error" in (result.health.error_message or "")


# --- Error resilience ----------------------------------------------------------------------

PROVIDER_CLASSES = [
    ("greenhouse", GreenhouseFetcher),
    ("lever", LeverFetcher),
    ("ashby", AshbyFetcher),
    ("smartrecruiters", SmartRecruitersFetcher),
    ("personio", PersonioFetcher),
]


@pytest.mark.parametrize(("provider", "cls"), PROVIDER_CLASSES)
async def test_404_is_error_without_retry(provider: str, cls: type):
    rec = Recorder(lambda r: httpx.Response(404, json={"ok": False, "error": "Document not found"}))
    async with mock_client(rec) as client:
        result = await no_backoff(cls).fetch(client, make_company(provider))
    assert len(rec.requests) == 1  # 4xx is never retried
    assert result.jobs == []
    assert result.health.status == "error"
    assert result.health.http_status == 404
    assert result.health.error_message == "HTTP 404"


@pytest.mark.parametrize(("provider", "cls"), PROVIDER_CLASSES)
async def test_500_retries_then_errors(provider: str, cls: type):
    rec = Recorder(lambda r: httpx.Response(500, text="boom"))
    async with mock_client(rec) as client:
        result = await no_backoff(cls).fetch(client, make_company(provider))
    assert len(rec.requests) == 3  # 1 attempt + 2 retries
    assert result.health.status == "error"
    assert result.health.http_status == 500
    assert "after 3 attempt(s)" in (result.health.error_message or "")


@pytest.mark.parametrize(("provider", "cls"), [p for p in PROVIDER_CLASSES if p[0] != "personio"])
async def test_malformed_json_is_error(provider: str, cls: type):
    rec = Recorder(lambda r: httpx.Response(200, content=b"{not json"))
    async with mock_client(rec) as client:
        result = await no_backoff(cls).fetch(client, make_company(provider))
    assert result.health.status == "error"
    assert result.health.http_status == 200
    assert "invalid JSON" in (result.health.error_message or "")


@pytest.mark.parametrize(
    ("provider", "cls", "payload"),
    [
        ("greenhouse", GreenhouseFetcher, {"unexpected": []}),
        ("lever", LeverFetcher, {"ok": True}),
        ("ashby", AshbyFetcher, []),
        ("smartrecruiters", SmartRecruitersFetcher, {"content": "nope"}),
    ],
)
async def test_unexpected_json_shape_is_error(provider: str, cls: type, payload: Any):
    rec = Recorder(lambda r: httpx.Response(200, json=payload))
    async with mock_client(rec) as client:
        result = await no_backoff(cls).fetch(client, make_company(provider))
    assert result.health.status == "error"
    assert "payload error" in (result.health.error_message or "")


async def test_malformed_xml_is_error():
    rec = Recorder(lambda r: httpx.Response(200, content=b"<workzag-jobs><position>"))
    async with mock_client(rec) as client:
        result = await no_backoff(PersonioFetcher).fetch(client, make_company("personio"))
    assert result.health.status == "error"
    assert result.health.http_status == 200


async def test_retry_recovers_after_transient_failures():
    responses = iter(
        [
            httpx.Response(503),
            httpx.Response(429, headers={"Retry-After": "0"}),
            httpx.Response(200, json=fixture_json("ashby_sample.json")),
        ]
    )
    rec = Recorder(lambda r: next(responses))
    async with mock_client(rec) as client:
        result = await no_backoff(AshbyFetcher).fetch(client, make_company("ashby"))
    assert len(rec.requests) == 3
    assert result.health.status == "ok"
    assert result.health.kept_jobs_count == 2


async def test_timeout_retries_then_errors():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    rec = Recorder(handler)
    async with mock_client(rec) as client:
        result = await no_backoff(GreenhouseFetcher).fetch(client, make_company("greenhouse"))
    assert len(rec.requests) == 3
    assert result.health.status == "error"
    assert result.health.http_status is None
    assert "ReadTimeout" in (result.health.error_message or "")


async def test_request_with_retry_does_not_retry_400():
    rec = Recorder(lambda r: httpx.Response(400))
    async with mock_client(rec) as client:
        with pytest.raises(FetchError) as exc_info:
            await request_with_retry(client, "https://example.com/x", backoff_base=0)
    assert exc_info.value.http_status == 400
    assert len(rec.requests) == 1


async def test_unexpected_exception_is_contained(monkeypatch: pytest.MonkeyPatch):
    fetcher = no_backoff(LeverFetcher)

    def explode(payload: Any, company: CompanyConfig) -> Any:
        raise RuntimeError("parser bug")

    monkeypatch.setattr(fetcher, "parse_payload", explode)
    rec = Recorder(lambda r: httpx.Response(200, json=[]))
    async with mock_client(rec) as client:
        result = await fetcher.fetch(client, make_company("lever"))
    assert result.health.status == "error"
    assert "RuntimeError" in (result.health.error_message or "")


# --- fetch_all_companies -------------------------------------------------------------------


def test_registry_covers_all_providers():
    assert set(FETCHER_REGISTRY) == {"greenhouse", "lever", "ashby", "smartrecruiters", "personio"}


async def test_fetch_all_companies_mixed_results():
    def handler(request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        if host == "boards-api.greenhouse.io":
            return httpx.Response(200, json=fixture_json("greenhouse_sample.json"))
        if host == "api.lever.co":
            return httpx.Response(404, json={"ok": False})
        if host == "api.ashbyhq.com":
            return httpx.Response(500)
        if host == "api.smartrecruiters.com":
            return httpx.Response(200, content=b"<html>not json</html>")
        if host.endswith(".jobs.personio.de") and path == "/xml":
            return httpx.Response(200, content=fixture_bytes("personio_sample.xml"))
        return httpx.Response(418)

    companies = [
        make_company("greenhouse", slug="gh-co"),
        make_company("lever", slug="lever-co"),
        make_company("ashby", slug="ashby-co"),
        make_company("smartrecruiters", slug="sr-co"),
        make_company("personio", slug="personio-co"),
    ]
    registry = {provider: no_backoff(cls) for provider, cls in PROVIDER_CLASSES}
    async with mock_client(handler) as client:
        results = await fetch_all_companies(
            companies, concurrency=2, client=client, registry=registry
        )

    assert [r.health.company_slug for r in results] == [c.slug for c in companies]
    statuses = {r.health.company_slug: r.health.status for r in results}
    assert statuses == {
        "gh-co": "ok",
        "lever-co": "error",
        "ashby-co": "error",
        "sr-co": "error",
        "personio-co": "ok",
    }
    assert len(results[0].jobs) == 3
    assert len(results[4].jobs) == 2
    assert all(r.jobs == [] for r in results[1:4])


async def test_fetch_all_companies_respects_concurrency_limit():
    import asyncio

    active = 0
    peak = 0

    class SlowFetcher(GreenhouseFetcher):
        async def _fetch_board(self, client, company):  # type: ignore[override]
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.01)
            active -= 1
            return await super()._fetch_board(client, company)

    companies = [make_company("greenhouse", slug=f"co-{i}", ats_token=f"t{i}") for i in range(8)]
    async with mock_client(lambda r: httpx.Response(200, json={"jobs": []})) as client:
        results = await fetch_all_companies(
            companies, concurrency=3, client=client, registry={"greenhouse": SlowFetcher()}
        )
    assert len(results) == 8
    assert all(r.health.status == "ok" for r in results)
    assert peak <= 3


async def test_fetch_all_companies_rejects_invalid_concurrency():
    with pytest.raises(ValueError):
        await fetch_all_companies([], concurrency=0)
