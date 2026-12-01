"""Offline tests for Phase 4 generators: stats, LinkedIn digest, README, jobs/*.md, docs."""

from __future__ import annotations

import json
import re
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

import job_tracker.main as main_module
from job_tracker.generators import generate_all
from job_tracker.generators.common import (
    SiteLinks,
    _normalize_git_remote,
    md_cell,
    resolve_repo_url,
    resolve_site_url,
    site_url_from_repo,
    slugify,
)
from job_tracker.generators.readme_gen import make_env, render_readme, write_markdown
from job_tracker.generators.stats_gen import build_weekly_stats, render_linkedin_digest

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = REPO_ROOT / "templates"
DOCS = REPO_ROOT / "docs"
SYNC = datetime(2026, 11, 30, 6, 0, tzinfo=UTC)
LINKS = SiteLinks(
    repo_url="https://github.com/acme/eu-tech-jobs-live",
    site_url="https://acme.github.io/eu-tech-jobs-live/",
)


def iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def job(uid: str, **overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "uid": uid,
        "company_slug": "acme",
        "company_name": "Acme",
        "title": "Senior Backend Engineer",
        "role_category": "Backend",
        "seniority": "Senior",
        "country": "Germany",
        "additional_countries": [],
        "location_raw": "Berlin",
        "workplace_type": "Hybrid",
        "visa_sponsorship": "unknown",
        "salary_range": None,
        "url": f"https://jobs.example.com/{uid}",
        "published_at": iso(SYNC - timedelta(days=2)),
        "date_precision": "published",
        "ats_provider": "greenhouse",
    }
    data.update(overrides)
    return data


@pytest.fixture
def payloads() -> tuple[dict[str, Any], dict[str, Any]]:
    jobs = [
        job("acme:1", published_at=iso(SYNC - timedelta(hours=2)), visa_sponsorship="likely",
            salary_range="EUR 80,000 - 100,000 per year"),
        job("acme:2", title="ML Engineer | Platform", role_category="AI / ML",
            published_at=iso(SYNC - timedelta(hours=30)), additional_countries=["Spain"]),
        job("beta:1", company_slug="beta", company_name="Beta", country="France",
            title="Data Analyst Intern", role_category="Data", seniority="Intern / Working Student",
            published_at=iso(SYNC - timedelta(days=5)), workplace_type="Remote",
            salary_range="€46K – €53K", ats_provider="lever"),
        job("beta:2", company_slug="beta", company_name="Beta", country="France",
            title="Junior Frontend Developer", role_category="Frontend",
            seniority="Junior / New Grad", published_at=iso(SYNC - timedelta(days=10))),
        job("gamma:1", company_slug="gamma", company_name="Gamma", country="Remote (Europe)",
            title="Staff SRE", role_category="DevOps / Cloud", seniority="Staff / Principal / Lead",
            workplace_type="Remote", published_at=iso(SYNC - timedelta(days=12)),
            ats_provider="ashby"),
    ]  # fmt: skip
    jobs_payload = {
        "generated_at": iso(SYNC),
        "max_age_days": 14,
        "total_jobs": len(jobs),
        "companies_synced": 3,
        "jobs": jobs,
    }
    health_payload = {"generated_at": iso(SYNC), "summary": {"raw_jobs": 1000}, "companies": []}
    return jobs_payload, health_payload


# --- URLs ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("remote", "expected"),
    [
        ("git@github.com:acme/eu-tech-jobs-live.git", "https://github.com/acme/eu-tech-jobs-live"),
        ("https://github.com/acme/eu-tech-jobs-live.git", "https://github.com/acme/eu-tech-jobs-live"),
        ("https://token@github.com/acme/repo", "https://github.com/acme/repo"),
        ("not a url", None),
    ],
)  # fmt: skip
def test_normalize_git_remote(remote: str, expected: str | None):
    assert _normalize_git_remote(remote) == expected


def test_site_url_derivation_and_env(monkeypatch):
    assert site_url_from_repo("https://github.com/Acme/eu-tech-jobs-live") == (
        "https://acme.github.io/eu-tech-jobs-live/"
    )
    assert site_url_from_repo("https://gitlab.com/acme/x") is None
    monkeypatch.setenv("REPO_URL", "https://github.com/env/repo/")
    assert resolve_repo_url(None, detect=False) == "https://github.com/env/repo"
    monkeypatch.delenv("REPO_URL")
    assert resolve_repo_url(None, detect=False) == "https://github.com/OWNER/eu-tech-jobs-live"
    assert resolve_repo_url("https://github.com/cli/repo", detect=False) == (
        "https://github.com/cli/repo"
    )
    monkeypatch.setenv("SITE_BASE_URL", "https://jobs.example.com")
    assert resolve_site_url("https://github.com/a/b") == "https://jobs.example.com/"
    monkeypatch.delenv("SITE_BASE_URL")
    assert resolve_site_url("https://github.com/a/b") == "https://a.github.io/b/"
    assert resolve_site_url("https://example.com/x") == "https://OWNER.github.io/eu-tech-jobs-live/"


def test_dashboard_deep_links():
    assert LINKS.dashboard() == LINKS.site_url
    assert LINKS.dashboard(country="Germany", role="AI / ML", fresh="24h", visa=1) == (
        "https://acme.github.io/eu-tech-jobs-live/?country=Germany&role=AI+%2F+ML&fresh=24h&visa=1"
    )
    assert slugify("Remote (Europe)") == "remote-europe"
    assert slugify("United Kingdom") == "united-kingdom"


# --- Weekly stats & digest -----------------------------------------------------------------


def test_weekly_stats_math(payloads):
    jobs_payload, health_payload = payloads
    stats = build_weekly_stats(
        jobs_payload, health_payload, LINKS, hq_countries={"acme": "Germany"}
    )
    h = stats["headline"]
    assert stats["window"] == {
        "start_utc": "2026-11-23T06:00:00Z",
        "end_utc": "2026-11-30T06:00:00Z",
        "days": 7,
    }
    assert h == {
        "active_fresh_jobs": 5,
        "new_in_last_7d": 3,
        "new_in_last_24h": 1,
        "active_companies": 3,
        "raw_jobs_scanned": 1000,
        "ghost_and_noise_filtered": 995,
        "visa_likely_jobs": 1,
        "remote_jobs": 2,
        "intern_working_student_jobs": 1,
        "junior_jobs": 1,
        "salary_disclosed_jobs": 2,
        "ai_ml_jobs": 1,
        "ai_data_jobs": 2,
    }
    countries = stats["top_countries"]
    assert [c["country"] for c in countries] == ["France", "Germany", "Remote (Europe)"]
    germany = countries[1]
    assert germany == {
        "country": "Germany",
        "active_jobs": 2,
        "new_last_7d": 2,
        "share_pct": 40.0,
        "visa_likely_jobs": 1,
        "dashboard_url": "https://acme.github.io/eu-tech-jobs-live/?country=Germany",
    }
    assert sum(c["share_pct"] for c in countries) == pytest.approx(100.0)

    companies = stats["top_hiring_companies"]
    assert [c["company_slug"] for c in companies] == ["acme", "beta", "gamma"]
    assert companies[0]["hq_country"] == "Germany"
    assert companies[0]["top_roles"] == ["AI / ML", "Backend"]
    assert companies[1]["new_last_7d"] == 1

    assert [s["uid"] for s in stats["salary_highlights"]] == ["acme:1", "beta:1"]
    assert [s["uid"] for s in stats["student_and_junior_spotlight"]] == ["beta:1", "beta:2"]
    assert stats["role_breakdown"][0] == {"name": "AI / ML", "count": 1, "share_pct": 20.0}
    assert {r["name"] for r in stats["ats_breakdown"]} == {"greenhouse", "lever", "ashby"}
    assert stats["links"]["add_company_url"].endswith("/issues/new?template=add-company.yml")
    assert stats["links"]["feedback_url"].endswith("/discussions/categories/feedback")


def test_linkedin_digest_has_three_populated_posts(payloads):
    jobs_payload, health_payload = payloads
    stats = build_weekly_stats(jobs_payload, health_payload, LINKS)
    digest = render_linkedin_digest(stats, LINKS)
    assert digest.count("## Post ") == 3
    assert "Weekly Market Pulse" in digest
    assert "AI/ML & Visa Sponsorship Spotlight" in digest
    assert "Intern / Working Student & Junior Spotlight" in digest
    assert "1,000 postings" in digest
    assert "995 of them (99.5%)" in digest
    assert "1. Acme — 2 open roles" in digest
    assert "EUR 80,000 - 100,000 per year" in digest
    assert "Data Analyst Intern @ Beta (France)" in digest
    assert "?role=AI+%2F+ML" in digest
    assert "?seniority=Intern+%2F+Working+Student" in digest
    assert "{" not in digest  # no unformatted placeholders


# --- README & jobs pages -------------------------------------------------------------------


def test_md_cell_escaping():
    assert md_cell("ML Engineer | Platform") == r"ML Engineer \| Platform"
    assert md_cell("line\nbreak\r\n  here") == "line break here"
    assert md_cell("<script>[x](y)") == r"\<script\>\[x\](y)"
    assert md_cell(None) == ""


def _table_rows(markdown: str, header_start: str) -> list[str]:
    lines = markdown.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(header_start))
    rows = []
    for line in lines[start + 2 :]:
        if not line.startswith("|"):
            break
        rows.append(line)
    return rows


def _cells(row: str) -> list[str]:
    return re.split(r"(?<!\\)\|", row.strip())[1:-1]


def test_readme_render(payloads, tmp_path):
    jobs_payload, health_payload = payloads
    stats = build_weekly_stats(jobs_payload, health_payload, LINKS)
    summary = write_markdown(tmp_path, TEMPLATES, jobs_payload, stats, LINKS)
    readme = (tmp_path / "README.md").read_text(encoding="utf-8")

    assert summary["readme_bytes"] < 100_000
    assert readme.startswith("<!-- AUTO-GENERATED")
    assert "# 🇪🇺 EU Tech & AI Jobs — Live" in readme
    assert "Active%20Fresh%20Jobs-5-" in readme
    assert "New%20in%2024h-1-" in readme
    assert "Last%20Sync-2026--11--30%2006%3A00%20UTC" in readme
    assert "demo-preview.gif" not in readme  # GIF absent -> no broken image
    assert "Why Anti-Ghost-Job Filtering?" in readme and "MIT License" in readme
    assert "zero ghost jobs" not in readme.lower()
    assert "Not affiliated with, endorsed by, or acting for any listed employer" in readme
    assert "not a recruitment agency or employment broker" in readme
    assert "saber.fazliahmadi@studium.uni-hamburg.de" in readme
    assert "within **24 hours**" in readme and "within **72 hours**" in readme
    assert "[Privacy & Legal](https://acme.github.io/eu-tech-jobs-live/privacy.html)" in readme
    assert "older, non-European, non-English, or off-target postings filtered" in readme
    assert (
        "Built & maintained by [Saber Fazliahmadi](https://github.com/saberfazliahmadi)" in readme
    )
    assert "[LinkedIn](https://www.linkedin.com/in/saberfazliahmadi/)" in readme

    job_rows = _table_rows(readme, "| Company | Role |")
    assert len(job_rows) == 5
    assert all(len(_cells(r)) == 6 for r in job_rows)  # pipe in a title never adds a column
    assert r"ML Engineer \| Platform" in readme
    assert "🔥 2h" in job_rows[0] and "🛂 Visa Likely" in job_rows[0]
    assert "💰 EUR 80,000 - 100,000 per year" in job_rows[0]

    country_rows = _table_rows(readme, "| Country |")
    assert [c.split()[1] for c in [_cells(r)[0] for r in country_rows]][:2] == [
        "France",
        "Germany",
    ]  # tie -> alphabetical
    assert "(jobs/spain.md)" in readme  # additional-country page is linked
    assert "?role=AI+%2F+ML" in readme and "?visa=1" in readme and "?salary=1" in readme


def test_readme_is_deterministic_and_lf(payloads, tmp_path):
    jobs_payload, health_payload = payloads
    stats = build_weekly_stats(jobs_payload, health_payload, LINKS)
    outputs = []
    for _ in range(2):
        write_markdown(tmp_path, TEMPLATES, jobs_payload, stats, LINKS)
        outputs.append((tmp_path / "README.md").read_bytes())
    assert outputs[0] == outputs[1]
    assert b"\r" not in outputs[0]
    assert outputs[0].endswith(b"\n") and not outputs[0].endswith(b"\n\n")


def test_readme_shows_gif_only_when_present(payloads, tmp_path):
    jobs_payload, health_payload = payloads
    stats = build_weekly_stats(jobs_payload, health_payload, LINKS)
    env = make_env(TEMPLATES)
    assert "demo-preview.gif" not in render_readme(
        env, jobs_payload, stats, LINKS, has_demo_gif=False
    )
    assert '<img src="docs/assets/demo-preview.gif"' in render_readme(
        env, jobs_payload, stats, LINKS, has_demo_gif=True
    )
    gif = tmp_path / "docs" / "assets" / "demo-preview.gif"
    gif.parent.mkdir(parents=True)
    gif.write_bytes(b"GIF89a")
    write_markdown(tmp_path, TEMPLATES, jobs_payload, stats, LINKS)
    assert "demo-preview.gif" in (tmp_path / "README.md").read_text(encoding="utf-8")


def test_readme_stays_under_100kb_with_many_jobs(payloads, tmp_path):
    jobs_payload, health_payload = payloads
    many = [
        job(f"bulk:{i}", title="Senior Staff Platform Engineer, Very Long Title " * 3,
            additional_countries=["Spain", "France", "Italy"], salary_range="EUR 1 - 2 " * 10)
        for i in range(3000)
    ]  # fmt: skip
    big = {**jobs_payload, "jobs": many}
    stats = build_weekly_stats(big, health_payload, LINKS)
    summary = write_markdown(tmp_path, TEMPLATES, big, stats, LINKS)
    assert summary["readme_bytes"] < 100_000


def test_jobs_pages_and_stale_pruning(payloads, tmp_path):
    jobs_payload, health_payload = payloads
    jobs_dir = tmp_path / "jobs"
    jobs_dir.mkdir()
    (jobs_dir / ".gitkeep").write_text("", encoding="utf-8")
    (jobs_dir / "iceland.md").write_text("stale", encoding="utf-8")
    (jobs_dir / "notes.txt").write_text("keep me", encoding="utf-8")

    stats = build_weekly_stats(jobs_payload, health_payload, LINKS)
    summary = write_markdown(tmp_path, TEMPLATES, jobs_payload, stats, LINKS)

    assert summary["pages"] == [
        "ai-ml.md",
        "france.md",
        "germany.md",
        "internships.md",
        "remote-europe.md",
        "spain.md",
    ]
    assert summary["removed"] == ["iceland.md"]
    assert not (jobs_dir / "iceland.md").exists()
    assert not (jobs_dir / ".gitkeep").exists()
    assert (jobs_dir / "notes.txt").exists()

    spain = (jobs_dir / "spain.md").read_text(encoding="utf-8")
    assert "ML Engineer" in spain  # matched via additional_countries
    assert "[⬅️ Back to README](../README.md)" in spain
    assert "?country=Spain" in spain
    assert all(len(_cells(r)) == 6 for r in _table_rows(spain, "| Company |"))

    ai = (jobs_dir / "ai-ml.md").read_text(encoding="utf-8")
    assert "ML Engineer" in ai and "Data Analyst Intern" in ai and "Backend" not in ai
    interns = (jobs_dir / "internships.md").read_text(encoding="utf-8")
    assert "Data Analyst Intern" in interns and "Junior Frontend Developer" in interns
    assert "Staff SRE" not in interns

    # A country that drops to zero jobs gets its page removed on the next run.
    fewer = {**jobs_payload, "jobs": [j for j in jobs_payload["jobs"] if j["country"] != "France"]}
    summary = write_markdown(
        tmp_path, TEMPLATES, fewer, build_weekly_stats(fewer, health_payload, LINKS), LINKS
    )
    assert "france.md" in summary["removed"]
    assert not (jobs_dir / "france.md").exists()


# --- Orchestration / CLI -------------------------------------------------------------------


def _seed_data(tmp_path: Path, payloads) -> Path:
    jobs_payload, health_payload = payloads
    data = tmp_path / "data"
    data.mkdir()
    (data / "jobs.json").write_text(json.dumps(jobs_payload), encoding="utf-8")
    (data / "sync_health.json").write_text(json.dumps(health_payload), encoding="utf-8")
    (data / "job_seen_history.json").write_text(
        json.dumps({"version": 1, "uids": {}, "fingerprints": {}}), encoding="utf-8"
    )
    return data


def test_generate_all_writes_every_artifact(payloads, tmp_path):
    data = _seed_data(tmp_path, payloads)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / ".gitkeep").write_text("", encoding="utf-8")
    generate_all(data_dir=data, root=tmp_path, links=LINKS, templates_dir=TEMPLATES)
    for path in [
        data / "weekly_stats.json",
        data / "linkedin_weekly_digest.md",
        tmp_path / "README.md",
        tmp_path / "jobs" / "germany.md",
        tmp_path / "docs" / "data" / "jobs.json",
        tmp_path / "docs" / "data" / "weekly_stats.json",
    ]:
        assert path.is_file(), path
        assert b"\r" not in path.read_bytes()
    assert not (tmp_path / "docs" / ".gitkeep").exists()
    assert (tmp_path / "docs" / "data" / "weekly_stats.json").read_bytes() == (
        data / "weekly_stats.json"
    ).read_bytes()
    stats_text = (data / "weekly_stats.json").read_text(encoding="utf-8")
    assert stats_text == json.dumps(json.loads(stats_text), indent=2, ensure_ascii=False) + "\n"


def test_cli_generate_only_is_offline(payloads, tmp_path, monkeypatch, capsys):
    data = _seed_data(tmp_path, payloads)

    async def no_network(*args, **kwargs):
        raise AssertionError("--generate-only must not fetch")

    monkeypatch.setattr(main_module, "fetch_all_companies", no_network)
    code = main_module.main(
        [
            "--generate-only",
            "--data-dir", str(data),
            "--root", str(tmp_path),
            "--templates-dir", str(TEMPLATES),
            "--companies-dir", str(tmp_path / "missing"),
            "--repo-url", "https://github.com/acme/eu-tech-jobs-live",
        ]
    )  # fmt: skip
    assert code == 0
    out = capsys.readouterr().out
    assert "Generated: README.md" in out and "https://acme.github.io/eu-tech-jobs-live/" in out
    docs_jobs = json.loads((tmp_path / "docs" / "data" / "jobs.json").read_text(encoding="utf-8"))
    assert docs_jobs["total_jobs"] == 5
    assert (tmp_path / "docs" / "data" / "weekly_stats.json").is_file()


def test_cli_generate_only_requires_data(tmp_path, capsys):
    code = main_module.main(["--generate-only", "--data-dir", str(tmp_path / "nothing")])
    assert code == 2
    assert "--generate-only needs" in capsys.readouterr().err


def test_cli_modes_are_mutually_exclusive():
    with pytest.raises(SystemExit):
        main_module.build_parser().parse_args(["--generate-only", "--skip-generate"])


# --- Static dashboard sanity -----------------------------------------------------------------


@pytest.mark.parametrize(
    "name", ["index.html", "styles.css", "app.js", "assets/favicon.svg", "assets/og-card.svg"]
)
def test_docs_assets_exist_utf8_lf(name: str):
    path = DOCS / name
    raw = path.read_bytes()
    assert b"\r" not in raw
    raw.decode("utf-8")
    assert raw.endswith(b"\n")


def test_index_html_references_and_meta():
    html = (DOCS / "index.html").read_text(encoding="utf-8")
    for ref in ['href="styles.css"', 'src="app.js"', 'href="assets/favicon.svg"']:
        assert ref in html
    for ref in re.findall(r'(?:src|href)="([^"#:]+)"', html):
        assert (DOCS / ref).is_file(), ref  # every relative reference resolves
    for prop in ("og:title", "og:description", "og:type"):
        assert f'property="{prop}"' in html
    for chip in ("new24", "visa", "intern", "ai", "remote", "salary"):
        assert f'data-preset="{chip}"' in html


def test_app_js_is_safe_and_balanced():
    js = (DOCS / "app.js").read_text(encoding="utf-8")
    assert "innerHTML" not in js
    assert "outerHTML" not in js and "insertAdjacentHTML" not in js
    assert "document.write" not in js and "eval(" not in js
    assert 'rel: "noopener noreferrer"' in js and 'target: "_blank"' in js
    assert "./data/jobs.json" in js and "./data/weekly_stats.json" in js
    assert "history.replaceState" in js and "localStorage" in js
    assert js.lstrip().startswith("/*") and js.rstrip().endswith("})();")


def test_app_js_passes_node_syntax_check():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed")
    import subprocess

    completed = subprocess.run(
        [node, "--check", str(DOCS / "app.js")], capture_output=True, text=True, check=False
    )
    assert completed.returncode == 0, completed.stderr


def test_intern_jobs_never_show_visa_badge(payloads, tmp_path):
    jobs_payload, health_payload = payloads
    intern = job("acme:intern", title="Software Engineering Intern (m/w/d)",
                 seniority="Intern / Working Student", visa_sponsorship="likely",
                 published_at=iso(SYNC - timedelta(hours=1)))  # fmt: skip
    payload = {**jobs_payload, "jobs": [intern, *jobs_payload["jobs"]]}
    stats = build_weekly_stats(payload, health_payload, LINKS)
    write_markdown(tmp_path, TEMPLATES, payload, stats, LINKS)
    for page in ("README.md", "jobs/internships.md", "jobs/germany.md"):
        row = next(
            line
            for line in (tmp_path / page).read_text(encoding="utf-8").splitlines()
            if "Software Engineering Intern" in line
        )
        assert "Visa Likely" not in row, page
    # Senior roles at the same employer keep the indicator.
    assert stats["headline"]["visa_likely_jobs"] == 1
    germany = next(c for c in stats["top_countries"] if c["country"] == "Germany")
    assert germany["active_jobs"] == 3 and germany["visa_likely_jobs"] == 1


def test_titles_keep_gender_suffixes_in_markdown(payloads, tmp_path):
    jobs_payload, health_payload = payloads
    suffixed = job("acme:mwd", title="Senior Data Engineer (m/w/d)",
                   published_at=iso(SYNC - timedelta(minutes=30)))  # fmt: skip
    payload = {**jobs_payload, "jobs": [suffixed, *jobs_payload["jobs"]]}
    write_markdown(
        tmp_path, TEMPLATES, payload, build_weekly_stats(payload, health_payload, LINKS), LINKS
    )
    assert "Senior Data Engineer (m/w/d)" in (tmp_path / "README.md").read_text(encoding="utf-8")
    assert "Senior Data Engineer (m/w/d)" in (tmp_path / "jobs" / "germany.md").read_text(
        encoding="utf-8"
    )


def test_digest_visa_wording_is_hedged(payloads):
    jobs_payload, health_payload = payloads
    digest = render_linkedin_digest(build_weekly_stats(jobs_payload, health_payload, LINKS), LINKS)
    assert "Employer-level indicator (unverified)" in digest
    assert "track record" not in digest
    assert "no ghost jobs" not in digest.lower()
