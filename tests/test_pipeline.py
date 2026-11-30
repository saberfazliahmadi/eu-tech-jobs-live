"""End-to-end offline pipeline tests (mocked fetch results, tmp_path outputs)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

import job_tracker.main as main_module
from job_tracker.fetchers import FetchResult
from job_tracker.filters.ghost_jobs import SeenLedger
from job_tracker.main import (
    FUNNEL_STAGES,
    HEALTH_FILE,
    JOBS_FILE,
    LEDGER_FILE,
    process_jobs,
    write_outputs,
)
from job_tracker.models import CompanyConfig, CompanySyncHealth, RawATSJob

NOW = datetime(2026, 11, 30, 6, 0, tzinfo=UTC)


def company(slug: str, provider: str = "greenhouse", **overrides: Any) -> CompanyConfig:
    data: dict[str, Any] = {
        "slug": slug,
        "name": slug.title(),
        "website": f"https://{slug}.example",
        "ats_provider": provider,
        "ats_token": slug,
        "hq_country": "Germany",
    }
    data.update(overrides)
    return CompanyConfig.model_validate(data)


def raw(c: CompanyConfig, job_id: str, title: str, location: str, **overrides: Any) -> RawATSJob:
    data: dict[str, Any] = {
        "ats_job_id": job_id,
        "company_slug": c.slug,
        "company_name": c.name,
        "ats_provider": c.ats_provider,
        "title": title,
        "location_raw": location,
        "url": f"https://{c.slug}.example/jobs/{job_id}",
        "published_at": NOW - timedelta(days=2),
        "date_precision": "published",
    }
    data.update(overrides)
    return RawATSJob.model_validate(data)


def ok(c: CompanyConfig, jobs: list[RawATSJob]) -> FetchResult:
    health = CompanySyncHealth(
        company_slug=c.slug,
        ats_provider=c.ats_provider,
        status="ok",
        http_status=200,
        raw_jobs_count=len(jobs),
        kept_jobs_count=len(jobs),
        checked_at=NOW,
    )
    return FetchResult(jobs=jobs, health=health)


def failed(c: CompanyConfig) -> FetchResult:
    health = CompanySyncHealth(
        company_slug=c.slug,
        ats_provider=c.ats_provider,
        status="error",
        http_status=404,
        error_message="HTTP 404",
        checked_at=NOW,
    )
    return FetchResult(jobs=[], health=health)


@pytest.fixture
def scenario() -> tuple[list[CompanyConfig], list[FetchResult]]:
    acme = company("acme", visa_sponsorship="likely", visa_notes="Relocation support")
    beta = company("beta", "lever", hq_country="France")
    broken = company("broken", "ashby")
    acme_jobs = [
        raw(acme, "1", "Senior Backend Engineer (m/w/d)", "Berlin, Germany",
            workplace_hint="Hybrid", salary_hint="EUR 80,000 - 100,000 per year"),
        raw(acme, "2", "Senior Backend Engineer (f/m/d)", "Munich, BY, DE",
            published_at=NOW - timedelta(days=1)),  # multi-city duplicate of #1
        raw(acme, "3", "Join our Talent Pool", "Berlin"),  # evergreen
        raw(acme, "4", "Machine Learning Engineer", "Berlin",
            published_at=NOW - timedelta(days=40)),  # stale
        raw(acme, "5", "Data Engineer", "Paris, TX"),  # non-Europe
        raw(acme, "6", "Softwareentwickler Java (m/w/d)", "Berlin"),  # non-English
        raw(acme, "7", "Account Executive", "Berlin"),  # non-tech
        raw(acme, "8", "Platform Engineer", "Berlin", published_at=None,
            date_precision="unknown"),  # no ATS date -> first_seen
        raw(acme, "9", "Staff Data Engineer", "Remote - EMEA",
            description_plain="Fluent German is nice to have."),
        raw(acme, "10", "Senior Frontend Engineer", "Berlin",
            description_plain="Fluent German (C1) is mandatory."),  # hidden language req
    ]  # fmt: skip
    beta_jobs = [
        raw(beta, "a", "Développeur Backend H/F", "Paris"),
        raw(beta, "b", "iOS Engineer", "Paris 🇫🇷", workplace_hint="remote",
            published_at=NOW - timedelta(hours=3)),
        raw(beta, "c", "Software Engineer", "Lyon", published_at=NOW - timedelta(days=9),
            date_precision="updated"),  # updated_at older than 7 days
    ]  # fmt: skip
    companies = [acme, beta, broken]
    results = [ok(acme, acme_jobs), ok(beta, beta_jobs), failed(broken)]
    return companies, results


def test_process_jobs_funnel_and_classification(scenario):
    companies, results = scenario
    result = process_jobs(companies, results, SeenLedger(), NOW)

    assert list(result.funnel) == list(FUNNEL_STAGES)
    assert result.funnel == {
        "raw": 13,
        "non_evergreen": 12,
        "fresh": 10,
        "europe": 9,
        "english": 6,
        "tech": 5,
        "deduped": 4,
    }
    assert result.merged_duplicates == 1
    stages = {r.uid: r.stage for r in result.rejections}
    assert stages == {
        "acme:3": "evergreen",
        "acme:4": "freshness",
        "beta:c": "freshness",
        "acme:5": "europe",
        "acme:6": "english",
        "acme:10": "english",
        "beta:a": "english",
        "acme:7": "tech",
    }

    by_uid = {j.uid: j for j in result.jobs}
    assert list(by_uid) == ["acme:8", "beta:b", "acme:2", "acme:9"]  # newest first

    backend = by_uid["acme:2"]  # newest of the duplicate pair is canonical
    assert backend.country == "Germany"
    assert backend.workplace_type == "Hybrid"
    assert backend.salary_range == "EUR 80,000 - 100,000 per year"
    assert backend.seniority == "Senior"
    assert backend.role_category == "Backend"
    assert backend.visa_sponsorship == "likely"
    assert backend.location_raw == "Munich, BY, DE; Berlin, Germany"

    ios = by_uid["beta:b"]
    assert (ios.country, ios.workplace_type, ios.role_category) == ("France", "Remote", "Mobile")

    platform = by_uid["acme:8"]
    assert platform.published_at == NOW  # first_seen fallback
    assert platform.date_precision == "unknown"

    staff = by_uid["acme:9"]
    assert staff.country == "Remote (Europe)"
    assert staff.seniority == "Staff / Principal / Lead"

    kept = {h.company_slug: h.kept_jobs_count for h in result.health}
    assert kept == {"acme": 3, "beta": 1, "broken": 0}
    assert [h.company_slug for h in result.health] == ["acme", "beta", "broken"]


def test_ledger_tracks_only_relevant_jobs(scenario):
    companies, results = scenario
    ledger = SeenLedger()
    process_jobs(companies, results, ledger, NOW)
    # relevant = passes evergreen/Europe/English/tech regardless of age (acme:4 is stale)
    assert set(ledger.uids) == {"acme:1", "acme:2", "acme:4", "acme:8", "acme:9", "beta:b",
                                "beta:c"}  # fmt: skip
    assert "acme::senior backend engineer::Germany" in ledger.fingerprints


def test_repost_with_new_id_is_aged_by_fingerprint():
    acme = company("acme")
    ledger = SeenLedger()
    first_run = NOW - timedelta(days=20)
    original = raw(acme, "100", "Senior Backend Engineer", "Berlin", published_at=None,
                   date_precision="unknown")  # fmt: skip
    process_jobs([acme], [ok(acme, [original])], ledger, first_run)

    repost = raw(acme, "200", "Senior Backend Engineer (m/w/d)", "Berlin",
                 published_at=NOW - timedelta(hours=1))  # fmt: skip
    result = process_jobs([acme], [ok(acme, [repost])], ledger, NOW)
    assert result.jobs == []
    assert result.rejections[0].stage == "freshness"
    assert ledger.uids["acme:200"].first_seen_at == NOW
    assert ledger.fingerprints["acme::senior backend engineer::Germany"].first_seen_at == (
        first_run
    )


def read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def test_write_outputs_are_canonical_and_deterministic(scenario, tmp_path):
    companies, results = scenario
    outputs: list[dict[str, bytes]] = []
    for _ in range(2):
        ledger = SeenLedger()
        result = process_jobs(companies, results, ledger, NOW)
        write_outputs(tmp_path, result, ledger, NOW, max_age_days=14)
        outputs.append({n: (tmp_path / n).read_bytes() for n in (JOBS_FILE, HEALTH_FILE,
                                                                   LEDGER_FILE)})  # fmt: skip
    assert outputs[0] == outputs[1]

    for name, data in outputs[0].items():
        assert b"\r" not in data, name
        text = data.decode("utf-8")
        assert text.endswith("}\n") and not text.endswith("\n\n"), name
        parsed = json.loads(text)
        assert text == json.dumps(parsed, indent=2, ensure_ascii=False,
                                  sort_keys=name == LEDGER_FILE) + "\n"  # fmt: skip

    jobs = read(tmp_path / JOBS_FILE)
    assert jobs["generated_at"] == "2026-11-30T06:00:00Z"
    assert jobs["max_age_days"] == 14
    assert jobs["total_jobs"] == 4
    assert jobs["companies_synced"] == 2
    assert [j["uid"] for j in jobs["jobs"]] == ["acme:8", "beta:b", "acme:2", "acme:9"]
    assert all("description_plain" not in j for j in jobs["jobs"])
    jobs_text = (tmp_path / JOBS_FILE).read_text(encoding="utf-8")
    assert "Paris 🇫🇷" not in jobs_text  # flag emoji cleaned from the display location
    assert next(j for j in jobs["jobs"] if j["uid"] == "beta:b")["location_raw"] == "Paris"

    health = read(tmp_path / HEALTH_FILE)
    assert health["summary"]["companies_total"] == 3
    assert health["summary"]["companies_ok"] == 2
    assert health["summary"]["companies_error"] == 1
    assert health["summary"]["kept_jobs"] == 4
    assert health["summary"]["funnel"]["raw"] == 13
    broken = next(c for c in health["companies"] if c["company_slug"] == "broken")
    assert broken["status"] == "error"

    ledger = read(tmp_path / LEDGER_FILE)
    assert ledger["version"] == 1
    assert list(ledger["uids"]) == sorted(ledger["uids"])


def test_no_ledger_write_leaves_ledger_untouched(scenario, tmp_path):
    companies, results = scenario
    ledger = SeenLedger()
    result = process_jobs(companies, results, ledger, NOW)
    write_outputs(tmp_path, result, ledger, NOW, max_age_days=14, write_ledger=False)
    assert (tmp_path / JOBS_FILE).exists()
    assert not (tmp_path / LEDGER_FILE).exists()


def test_cli_main_end_to_end(scenario, tmp_path, monkeypatch, capsys):
    companies, results = scenario
    companies_dir = tmp_path / "companies"
    companies_dir.mkdir()
    for c in companies:
        (companies_dir / f"{c.slug}.json").write_text(
            c.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
    data_dir = tmp_path / "data"
    # A pre-existing ledger entry 61 days idle must be pruned on write.
    data_dir.mkdir()
    stale = {"first_seen_at": "2026-01-01T00:00:00Z", "last_seen_at": "2026-01-01T00:00:00Z"}
    (data_dir / LEDGER_FILE).write_text(
        json.dumps({"version": 1, "uids": {"gone:1": stale}, "fingerprints": {}}),
        encoding="utf-8",
    )

    async def fake_fetch(cs, concurrency=10, **kwargs):
        by_slug = {r.health.company_slug: r for r in results}
        return [by_slug[c.slug] for c in cs]

    monkeypatch.setattr(main_module, "fetch_all_companies", fake_fetch)
    templates = Path(__file__).resolve().parent.parent / "templates"
    exit_code = main_module.main(
        [
            "--companies-dir", str(companies_dir),
            "--data-dir", str(data_dir),
            "--root", str(tmp_path),  # never write README/jobs/docs into the real repo
            "--templates-dir", str(templates),
            "--repo-url", "https://github.com/acme/eu-tech-jobs-live",
        ]
    )  # fmt: skip
    assert exit_code == 0
    # The default run also generates every Phase 4 artifact under --root.
    assert (tmp_path / "README.md").is_file()
    assert (tmp_path / "jobs" / "germany.md").is_file()
    assert (tmp_path / "docs" / "data" / "jobs.json").is_file()
    assert (data_dir / "weekly_stats.json").is_file()
    out = capsys.readouterr().out
    assert "Funnel:" in out and "Deduped" in out and "ERROR broken: HTTP 404" in out

    jobs = read(data_dir / JOBS_FILE)
    assert jobs["companies_synced"] == 2
    assert jobs["total_jobs"] >= 1
    ledger = read(data_dir / LEDGER_FILE)
    assert "gone:1" not in ledger["uids"]


def test_cli_registry_error_returns_2(tmp_path, capsys):
    bad = tmp_path / "companies"
    bad.mkdir()
    (bad / "x.json").write_text("{", encoding="utf-8")
    assert main_module.main(["--companies-dir", str(bad), "--data-dir", str(tmp_path)]) == 2
    assert "Registry error" in capsys.readouterr().err
