"""Phase 5: GitHub workflow/template validation, security lint and issue-to-PR helper tests."""

from __future__ import annotations

import json
import re
import struct
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, get_args

import pytest
import yaml

from job_tracker import issue_to_pr
from job_tracker.fetchers import FetchResult
from job_tracker.generators import update_social_meta
from job_tracker.issue_to_pr import (
    IssueToPrError,
    build_company,
    parse_ats_url,
    parse_issue_form,
    process_issue,
)
from job_tracker.models import CompanyConfig, CompanySyncHealth, RawATSJob, SupportedCountry
from job_tracker.registry import load_company_file

ROOT = Path(__file__).resolve().parent.parent
GITHUB = ROOT / ".github"
WORKFLOWS = sorted((GITHUB / "workflows").glob("*.yml"))
ALL_YAML = sorted(GITHUB.rglob("*.yml"))
UNTRUSTED_CONTEXTS = re.compile(
    r"github\.event\.(?:issue\.(?:body|title)|comment\.body|pull_request\.(?:title|body|head\.ref)"
    r"|review\.body|review_comment\.body|discussion\.(?:title|body)|head_commit\.message)"
)
REFERRAL_SLUGS = {
    "referrals-dach",
    "referrals-benelux-uk-ie",
    "referrals-rest-of-europe-remote",
    "hiring-managers-direct-teams",
}


def load_yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def triggers(workflow: dict[str, Any]) -> dict[str, Any]:
    # PyYAML (YAML 1.1) parses the bare key `on` as boolean True.
    return workflow.get("on", workflow.get(True))


def all_steps(workflow: dict[str, Any]):
    for job_name, job in workflow["jobs"].items():
        for step in job.get("steps", []):
            yield job_name, step


# --- YAML validity & formatting ------------------------------------------------------------


def test_expected_github_files_exist():
    names = {p.relative_to(GITHUB).as_posix() for p in ALL_YAML}
    assert {
        "workflows/sync-jobs.yml",
        "workflows/validate-pr.yml",
        "workflows/lock-stale-referrals.yml",
        "workflows/issue-to-pr.yml",
        "ISSUE_TEMPLATE/add-company.yml",
        "ISSUE_TEMPLATE/config.yml",
        "DISCUSSION_TEMPLATE/referrals-dach.yml",
        "DISCUSSION_TEMPLATE/referrals-benelux-uk-ie.yml",
        "DISCUSSION_TEMPLATE/referrals-rest-of-europe-remote.yml",
        "DISCUSSION_TEMPLATE/hiring-managers-direct-teams.yml",
    } <= names


@pytest.mark.parametrize("path", ALL_YAML, ids=lambda p: p.relative_to(GITHUB).as_posix())
def test_yaml_is_valid_utf8_lf(path: Path):
    raw = path.read_bytes()
    assert b"\r" not in raw
    assert raw.endswith(b"\n")
    raw.decode("utf-8")
    assert isinstance(load_yaml(path), dict)


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_workflows_have_permissions_and_timeouts(path: Path):
    workflow = load_yaml(path)
    assert "permissions" in workflow, "workflow-level permissions must be explicit"
    assert triggers(workflow)
    for name, job in workflow["jobs"].items():
        assert isinstance(job.get("timeout-minutes"), int), f"{name} needs timeout-minutes"
        assert job["runs-on"] == "ubuntu-latest"


# --- Security lint -------------------------------------------------------------------------


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_no_untrusted_context_in_run_or_script(path: Path):
    """Untrusted event fields may only reach shell/JS through `env:` (no ${{ }} injection)."""
    workflow = load_yaml(path)
    for job_name, step in all_steps(workflow):
        run = step.get("run", "")
        assert not UNTRUSTED_CONTEXTS.search(run), f"{path.name}:{job_name} interpolates input"
        # Stricter: run scripts never use ${{ }} at all - every value goes through env.
        assert "${{" not in run, f"{path.name}:{job_name}: use env vars instead of ${{{{ }}}}"
        script = (step.get("with") or {}).get("script", "")
        assert not UNTRUSTED_CONTEXTS.search(script)
        assert "${{" not in script


def test_untrusted_issue_fields_are_passed_via_env_only():
    workflow = load_yaml(GITHUB / "workflows" / "issue-to-pr.yml")
    build = next(s for _, s in all_steps(workflow) if s.get("id") == "build")
    assert build["env"]["ISSUE_BODY"] == "${{ github.event.issue.body }}"
    assert build["env"]["ISSUE_TITLE"] == "${{ github.event.issue.title }}"
    assert "python -m job_tracker.issue_to_pr" in build["run"]


def test_workflow_specific_contracts():
    sync = load_yaml(GITHUB / "workflows" / "sync-jobs.yml")
    assert triggers(sync)["schedule"][0]["cron"] == "17 6 * * *"
    assert "workflow_dispatch" in triggers(sync)
    assert sync["concurrency"] == {"group": "sync-jobs-and-deploy", "cancel-in-progress": False}
    assert sync["jobs"]["sync"]["permissions"] == {"contents": "write"}
    deploy = sync["jobs"]["deploy-pages"]
    assert deploy["needs"] == "sync"
    assert deploy["permissions"] == {"pages": "write", "id-token": "write"}
    assert deploy["environment"]["name"] == "github-pages"
    sync_text = (GITHUB / "workflows" / "sync-jobs.yml").read_text(encoding="utf-8")
    for needle in (
        "actions/upload-pages-artifact@v3",
        "actions/deploy-pages@v4",
        "int(total * 0.5)",
        "total_jobs < 20",
        "git pull --rebase origin main",
        "[skip ci]",
    ):
        assert needle in sync_text

    validate = load_yaml(GITHUB / "workflows" / "validate-pr.yml")
    assert validate["permissions"] == {"contents": "read"}
    assert set(triggers(validate)) == {"pull_request", "push"}
    validate_text = (GITHUB / "workflows" / "validate-pr.yml").read_text(encoding="utf-8")
    assert "--generate-only --no-ledger-write --root /tmp/ci-gen-check" in validate_text
    assert "--diff-filter=AM" in validate_text and "--verify-files" in validate_text

    issue = load_yaml(GITHUB / "workflows" / "issue-to-pr.yml")
    assert triggers(issue) == {"issues": {"types": ["labeled"]}}
    condition = issue["jobs"]["build-pr"]["if"]
    assert "'create-pr'" in condition and "'company-request'" in condition
    issue_text = (GITHUB / "workflows" / "issue-to-pr.yml").read_text(encoding="utf-8")
    assert "gh pr create --draft" in issue_text and "--remove-label create-pr" in issue_text
    assert "getCollaboratorPermissionLevel" in issue_text

    lock = load_yaml(GITHUB / "workflows" / "lock-stale-referrals.yml")
    assert triggers(lock)["schedule"][0]["cron"] == "30 7 * * 1,4"
    assert lock["permissions"] == {"discussions": "write"}


# --- Consistency ---------------------------------------------------------------------------


def test_referral_slugs_match_discussion_templates():
    lock = load_yaml(GITHUB / "workflows" / "lock-stale-referrals.yml")
    step = lock["jobs"]["lock"]["steps"][0]
    slugs = set(step["env"]["REFERRAL_CATEGORY_SLUGS"].split(","))
    templates = {p.stem for p in (GITHUB / "DISCUSSION_TEMPLATE").glob("*.yml")}
    assert slugs == templates == REFERRAL_SLUGS


@pytest.mark.parametrize("path", sorted((GITHUB / "DISCUSSION_TEMPLATE").glob("*.yml")))
def test_discussion_templates_are_zero_pii(path: Path):
    template = load_yaml(path)
    text = path.read_text(encoding="utf-8")
    assert template["title"] and template["body"]
    assert "Never post personal data" in text and "[CLOSED]" in text
    assert "Minimal-Data" in text and "Zero-PII" not in text
    assert "Not a recruitment agency" in text and "not verified" in text
    assert "ahmadi.saber.germany@gmail.com" in text and "72 hours" in text
    assert "work permit yes/no" not in text  # no immigration-status proxy data from candidates
    assert "Location / relocation needed: <city or remote> (optional)" in text
    assert (
        "Profile: <optional public link (GitHub/LinkedIn) — or ask the referrer to reach out>"
        in text
    )
    assert text.count("```") == 2  # candidate template is a closed code block
    assert not any(
        item.get("type") == "input" and "email" in item["id"] for item in template["body"]
    )


def test_issue_form_matches_issue_to_pr_fields():
    form = load_yaml(GITHUB / "ISSUE_TEMPLATE" / "add-company.yml")
    assert form["labels"] == ["company-request"]
    labels = [item["attributes"]["label"] for item in form["body"] if item["type"] != "markdown"]
    for field in (
        issue_to_pr.FIELD_COMPANY,
        issue_to_pr.FIELD_WEBSITE,
        issue_to_pr.FIELD_ATS_URL,
        issue_to_pr.FIELD_PROVIDER,
        issue_to_pr.FIELD_COUNTRY,
        issue_to_pr.FIELD_VISA,
        issue_to_pr.FIELD_NOTES,
    ):
        assert field in labels
    country = next(i for i in form["body"] if i.get("id") == "hq_country")
    assert country["attributes"]["options"] == list(get_args(SupportedCountry))


def test_issue_config_disables_blank_issues():
    config = load_yaml(GITHUB / "ISSUE_TEMPLATE" / "config.yml")
    assert config["blank_issues_enabled"] is False
    urls = [link["url"] for link in config["contact_links"]]
    assert any(u.endswith("/discussions") for u in urls)
    assert any(u.endswith("/discussions/categories/feedback") for u in urls)


def test_community_docs_exist():
    contributing = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    for needle in (
        "Add a company",
        "--verify-files",
        "Minimal-Data",
        "visa_sponsorship",
        "not a recruitment agency or employment broker",
        "ahmadi.saber.germany@gmail.com",
        "within **24 hours**",
        "within **72 hours**",
    ):
        assert needle in contributing
    assert "Zero-PII" not in contributing and "work permit yes/no" not in contributing
    assert not (ROOT / "docs" / "LAUNCH_CHECKLIST.md").exists()  # never deployed to Pages
    checklist = (ROOT / ".github" / "LAUNCH_CHECKLIST.md").read_text(encoding="utf-8")
    for needle in ("Minimal-Data", "Not a recruitment agency", "72 hours", "privacy.html"):
        assert needle in checklist
    assert "Zero-PII" not in checklist and "work permit yes/no" not in checklist
    for slug in REFERRAL_SLUGS | {"feedback"}:
        assert f"`{slug}`" in checklist
    assert "--generate-only" in checklist and "GitHub Actions" in checklist


# --- Social card ---------------------------------------------------------------------------


def test_og_card_png_is_1200x630():
    data = (ROOT / "docs" / "assets" / "og-card.png").read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert data[12:16] == b"IHDR"
    assert struct.unpack(">II", data[16:24]) == (1200, 630)


def test_index_html_open_graph_tags():
    html = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    image = re.search(r'property="og:image" content="([^"]+)"', html).group(1)
    assert image.startswith("https://") and image.endswith("/assets/og-card.png")
    assert 'property="og:image:width" content="1200"' in html
    assert 'property="og:image:height" content="630"' in html
    assert re.search(r'name="twitter:image" content="https://[^"]+/assets/og-card\.png"', html)
    assert "og-card.svg" not in html
    assert "zero ghost jobs" not in html.lower()


def test_update_social_meta_rewrites_absolute_urls(tmp_path):
    index = tmp_path / "index.html"
    index.write_text(
        '<meta property="og:url" content="x">\n<meta property="og:image" content="y">\n'
        '<meta name="twitter:image" content="z">\n<meta property="og:title" content="keep">\n',
        encoding="utf-8",
    )
    assert update_social_meta(index, "https://acme.github.io/repo/") is True
    text = index.read_text(encoding="utf-8")
    assert 'og:url" content="https://acme.github.io/repo/"' in text
    assert text.count("https://acme.github.io/repo/assets/og-card.png") == 2
    assert 'og:title" content="keep"' in text
    assert update_social_meta(index, "https://acme.github.io/repo/") is False  # idempotent


# --- issue_to_pr: parsing ------------------------------------------------------------------


def issue_body(**overrides: str) -> str:
    fields = {
        "Company Name": "Acme AI",
        "Company Website": "acme.example",
        "Careers Page / ATS Board URL": "https://job-boards.greenhouse.io/acmeai",
        "ATS Provider": "Greenhouse",
        "European HQ / Main Hiring Country": "Germany",
        "Visa Sponsorship (optional)": "_No response_",
        "Notes": "Big ML team in Berlin.\nEnglish is the working language.",
        "Quality & privacy checklist": "- [X] The company hires tech roles\n- [X] No personal data",
    }
    fields.update(overrides)
    return "\n\n".join(f"### {k}\n\n{v}" for k, v in fields.items()) + "\n"


def test_parse_issue_form_handles_multiline_and_no_response():
    fields = parse_issue_form(issue_body())
    assert fields["Company Name"] == "Acme AI"
    assert fields["Visa Sponsorship (optional)"] is None
    assert fields["Notes"] == "Big ML team in Berlin.\nEnglish is the working language."
    assert fields["Quality & privacy checklist"].startswith("- [X]")
    assert parse_issue_form("### Empty\n\n\n### Next\n\nvalue\r\n") == {
        "Empty": None,
        "Next": "value",
    }


@pytest.mark.parametrize(
    ("url", "provider", "token", "region", "tld"),
    [
        ("https://boards.greenhouse.io/acmeai", "greenhouse", "acmeai", "us", "de"),
        ("https://job-boards.greenhouse.io/acmeai/jobs/123", "greenhouse", "acmeai", "us", "de"),
        ("https://job-boards.eu.greenhouse.io/acmeai", "greenhouse", "acmeai", "us", "de"),
        ("https://boards.greenhouse.io/embed/job_board?for=acmeai", "greenhouse", "acmeai", "us",
         "de"),
        ("jobs.ashbyhq.com/Acme", "ashby", "Acme", "us", "de"),
        ("https://jobs.lever.co/acme/abc-123", "lever", "acme", "us", "de"),
        ("https://jobs.eu.lever.co/acme", "lever", "acme", "eu", "de"),
        ("https://jobs.smartrecruiters.com/AcmeGroup/7440001", "smartrecruiters", "AcmeGroup",
         "us", "de"),
        ("https://acme.jobs.personio.de/job/123", "personio", "acme", "us", "de"),
        ("https://acme.jobs.personio.com", "personio", "acme", "us", "com"),
    ],
)  # fmt: skip
def test_parse_ats_url_all_providers(url, provider, token, region, tld):
    target = parse_ats_url(url)
    assert (target.provider, target.token, target.ats_region, target.personio_tld) == (
        provider,
        token,
        region,
        tld,
    )


@pytest.mark.parametrize(
    "url",
    [
        "https://www.linkedin.com/company/acme/jobs",
        "https://acme.example/careers",
        "https://job-boards.greenhouse.io/",
        "ftp://jobs.lever.co/acme",
        "javascript:alert(1)",
        "https://jobs.lever.co/acme;rm -rf",
        "",
    ],
)
def test_parse_ats_url_rejects_unsupported(url):
    with pytest.raises(IssueToPrError):
        parse_ats_url(url)


# --- issue_to_pr: registry checks ----------------------------------------------------------


def write_company(directory: Path, slug: str, provider: str, token: str) -> None:
    data = {
        "slug": slug,
        "name": slug.title(),
        "website": f"https://{slug}.example",
        "ats_provider": provider,
        "ats_token": token,
        "hq_country": "Germany",
    }
    (directory / f"{slug}.json").write_text(json.dumps(data), encoding="utf-8")


def test_build_company_rejects_duplicates(tmp_path):
    write_company(tmp_path, "acme-ai", "lever", "acme")
    with pytest.raises(IssueToPrError, match="already exists"):
        build_company(parse_issue_form(issue_body()), tmp_path)

    other = tmp_path / "other"
    other.mkdir()
    write_company(other, "existing", "greenhouse", "AcmeAI")  # same board, different case
    with pytest.raises(IssueToPrError, match="already tracked"):
        build_company(parse_issue_form(issue_body()), other)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"Company Name": "_No response_"}, "Missing required field"),
        ({"ATS Provider": "Lever"}, "does not match the URL"),
        ({"European HQ / Main Hiring Country": "United States"}, "not a supported"),
        ({"Careers Page / ATS Board URL": "https://acme.example/careers"}, "not a supported"),
        ({"Company Name": "!!!"}, "valid slug"),
        ({"Company Website": "not a url at all"}, "invalid"),
    ],
)
def test_build_company_validation_errors(tmp_path, overrides, message):
    with pytest.raises(IssueToPrError, match=message):
        build_company(parse_issue_form(issue_body(**overrides)), tmp_path)


def test_visa_claims_are_never_trusted(tmp_path):
    body = issue_body(
        **{"Visa Sponsorship (optional)": "Publicly offers relocation / visa support"}
    )
    config, data = build_company(parse_issue_form(body), tmp_path)
    assert config.visa_sponsorship == "unknown"
    assert data["visa_sponsorship"] == "unknown" and data["visa_notes"] is None


# --- issue_to_pr: probing & end-to-end -----------------------------------------------------

NOW = datetime(2026, 11, 30, 6, 0, tzinfo=UTC)


def fake_fetcher(status: str = "ok", http_status: int | None = 200, jobs: int = 12):
    locations = (
        ["Berlin, Germany"] * 6
        + ["Munich, Germany"] * 3
        + ["Remote - EMEA"] * 2
        + ["@everyone <b>London</b> | x"]
    )

    async def fetch(companies: list[CompanyConfig]) -> list[FetchResult]:
        company = companies[0]
        raw = [
            RawATSJob(
                ats_job_id=str(i),
                company_slug=company.slug,
                company_name=company.name,
                ats_provider=company.ats_provider,
                title=f"Senior Engineer {i}" if i else "ML Engineer @team <script>",
                location_raw=locations[i % len(locations)],
                url=f"https://example.com/jobs/{i}",
            )
            for i in range(jobs)
        ]
        health = CompanySyncHealth(
            company_slug=company.slug,
            ats_provider=company.ats_provider,
            status=status,
            http_status=http_status,
            raw_jobs_count=jobs,
            kept_jobs_count=jobs,
            error_message=None if status == "ok" else f"HTTP {http_status}",
            checked_at=NOW,
        )
        return [FetchResult(jobs=raw if status == "ok" else [], health=health)]

    return fetch


@pytest.mark.parametrize(
    ("fetcher", "message"),
    [
        (fake_fetcher(status="error", http_status=404, jobs=0), "could not be fetched"),
        (fake_fetcher(jobs=0), "0 open jobs"),
    ],
)
def test_probe_failures_are_clean(tmp_path, fetcher, message):
    with pytest.raises(IssueToPrError, match=message):
        process_issue(issue_body(), tmp_path, fetcher=fetcher)
    assert list(tmp_path.glob("*.json")) == []  # nothing written on failure


def test_process_issue_end_to_end(tmp_path):
    result = process_issue(
        issue_body(),
        tmp_path,
        issue_number=42,
        issue_author="octo-user",
        fetcher=fake_fetcher(),
    )
    path = tmp_path / "acme-ai.json"
    assert result.path == path
    raw = path.read_bytes()
    assert b"\r" not in raw and raw.endswith(b"}\n")
    data = json.loads(raw)
    assert raw.decode("utf-8") == json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    assert list(data) == [
        "slug", "name", "website", "ats_provider", "ats_token", "ats_region", "personio_tld",
        "hq_country", "visa_sponsorship", "visa_notes", "english_friendly", "tags",
    ]  # fmt: skip
    assert data["visa_sponsorship"] == "unknown"
    assert data["website"] == "https://acme.example/"
    company = load_company_file(path)
    assert (company.ats_provider, company.ats_token) == ("greenhouse", "acmeai")

    summary = result.summary
    assert "| HTTP status | 200 |" in summary
    assert "| Raw jobs found | **12** |" in summary
    assert "1. Berlin, Germany — 6 job(s)" in summary
    assert "2. Munich, Germany — 3 job(s)" in summary
    assert summary.count("\n- Senior Engineer") + summary.count("\n- ML Engineer") == 5
    assert "Closes #42" in summary and "Requested by @octo-user." in summary
    # Third-party text is escaped and cannot ping users or inject HTML.
    assert "@everyone" not in summary and "@team" not in summary
    assert "<script>" not in summary and "<b>" not in summary
    assert "Big ML team in Berlin." in summary


def test_cli_success_writes_outputs(tmp_path, monkeypatch):
    output = tmp_path / "gh_output"
    monkeypatch.setenv("ISSUE_BODY", issue_body())
    monkeypatch.setenv("ISSUE_NUMBER", "7")
    monkeypatch.setenv("ISSUE_AUTHOR", "octo-user")
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    companies = tmp_path / "companies"
    companies.mkdir()
    pr_body = tmp_path / "pr.md"
    code = issue_to_pr.main(
        ["--companies-dir", str(companies), "--pr-body-out", str(pr_body)],
        fetcher=fake_fetcher(),
    )
    assert code == 0
    assert "Closes #7" in pr_body.read_text(encoding="utf-8")
    outputs = output.read_text(encoding="utf-8")
    assert "slug=acme-ai\n" in outputs
    assert f"file={(companies / 'acme-ai.json').as_posix()}\n" in outputs


def test_cli_failure_writes_polite_comment(tmp_path, monkeypatch):
    body_file = tmp_path / "body.md"
    body_file.write_text(
        issue_body(**{"Careers Page / ATS Board URL": "https://www.linkedin.com/company/acme"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("ISSUE_AUTHOR", "octo-user")
    error_out = tmp_path / "error.md"
    code = issue_to_pr.main(
        ["--body-file", str(body_file), "--companies-dir", str(tmp_path), "--error-out",
         str(error_out)],
        fetcher=fake_fetcher(),
    )  # fmt: skip
    assert code == 1
    comment = error_out.read_text(encoding="utf-8")
    assert comment.startswith("Thanks @octo-user!")
    assert "not a supported public ATS board" in comment and "`create-pr`" in comment


def test_cli_requires_body(monkeypatch):
    monkeypatch.delenv("ISSUE_BODY", raising=False)
    assert issue_to_pr.main([]) == 2


def test_cli_ignores_suspicious_author(tmp_path, monkeypatch):
    monkeypatch.setenv("ISSUE_BODY", issue_body())
    monkeypatch.setenv("ISSUE_AUTHOR", "evil\n@everyone")
    pr_body = tmp_path / "pr.md"
    issue_to_pr.main(
        ["--companies-dir", str(tmp_path), "--pr-body-out", str(pr_body)], fetcher=fake_fetcher()
    )
    assert "@everyone" not in pr_body.read_text(encoding="utf-8")


# --- Maintainer attribution ----------------------------------------------------------------

OWNER = "Saber Fazliahmadi"
GITHUB_PROFILE = "https://github.com/saberfazliahmadi"
LINKEDIN = "https://www.linkedin.com/in/saberfazliahmadi/"


def test_license_copyright_owner():
    assert "Copyright (c) 2026 Saber Fazliahmadi" in (ROOT / "LICENSE").read_text(encoding="utf-8")


def test_package_metadata_author_and_urls():
    import tomllib

    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["authors"] == [{"name": OWNER}]
    assert project["urls"]["Repository"] == f"{GITHUB_PROFILE}/eu-tech-jobs-live"
    assert (
        project["urls"]["Live Dashboard"] == "https://saberfazliahmadi.github.io/eu-tech-jobs-live/"
    )
    assert set(project["urls"]) == {"Homepage", "Repository", "Issues", "Live Dashboard"}


def test_generated_readme_has_maintainer_footer():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert OWNER in readme and LINKEDIN in readme
    assert len(readme.encode("utf-8")) < 100_000


def test_dashboard_author_meta_and_footer_links():
    html = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    assert f'<meta name="author" content="{OWNER}">' in html
    footer = html[html.index("<footer") : html.index("</footer>")]
    links = re.findall(r'<a href="([^"]+)" target="_blank" rel="noopener noreferrer">', footer)
    assert GITHUB_PROFILE in links and LINKEDIN in links
    assert f"{GITHUB_PROFILE}/eu-tech-jobs-live" in links
    assert any(link.endswith("/LICENSE") for link in links)
    # every external footer link opens safely in a new tab
    assert footer.count('href="https://') == footer.count('rel="noopener noreferrer"')


def test_social_card_byline():
    svg = (ROOT / "docs" / "assets" / "og-card.svg").read_text(encoding="utf-8")
    assert OWNER in svg and "github.com/saberfazliahmadi/eu-tech-jobs-live" in svg
    png = (ROOT / "docs" / "assets" / "og-card.png").read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", png[16:24]) == (1200, 630)


# --- Legal & compliance hardening ------------------------------------------------------------

CONTACT = "ahmadi.saber.germany@gmail.com"


def test_privacy_page_content_and_link():
    page = (ROOT / "docs" / "privacy.html").read_text(encoding="utf-8")
    raw = (ROOT / "docs" / "privacy.html").read_bytes()
    assert b"\r" not in raw and raw.endswith(b"\n")
    for needle in (
        "Saber Fazliahmadi",
        CONTACT,
        "GitHub Pages",
        "IP address",
        "localStorage",
        "eutj-saved",
        "eutj-applied",
        "eutj-theme",
        "eutj-skills",
        "never uploaded, never transmitted over the network and never stored",
        "No cookies",
        "TDDDG",
        "Art. 17",
        "72 hours",
        "24 hours",
        "not a recruitment agency or employment broker",
        "European Union",
        "supervisory authority",
        "non-commercial",
    ):
        assert needle in page, needle
    assert 'href="./index.html"' in page and 'href="styles.css"' in page
    # same-origin only: no external scripts, stylesheets, fonts or images
    assert not re.search(r'<(?:script|link|img)[^>]+(?:src|href)="https?://', page)
    index = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    assert '<a href="./privacy.html">Privacy &amp; Legal</a>' in index


def test_dashboard_disclaimer_and_filtered_kpi():
    html = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    assert "not affiliated with, endorsed by, or acting for any listed employer" in html
    assert "not a recruitment agency" in html
    assert 'id="kpi-filtered"' in html and "Filtered out" in html
    assert "kpi-ghost-box" not in html
    js = (ROOT / "docs" / "app.js").read_text(encoding="utf-8")
    assert 'job.seniority !== "Intern / Working Student"' in js  # badge + Visa chip
    assert 'notation: "compact"' in js and "ghost_and_noise_filtered" in js
    assert "Employer-level indicator (unverified)" in js
    assert "Employer known to support" not in js


def test_social_card_wording():
    svg = (ROOT / "docs" / "assets" / "og-card.svg").read_text(encoding="utf-8")
    assert "Job X-Ray" in svg and "Local Skill Match" in svg and "Zero ghost jobs" not in svg


def test_user_agent_points_to_repository():
    from job_tracker.fetchers.base import USER_AGENT

    assert (
        USER_AGENT
        == "eu-tech-jobs-live/0.1 (+https://github.com/saberfazliahmadi/eu-tech-jobs-live)"
    )


def test_no_real_third_party_ids_in_fixtures():
    fixtures = "".join(
        p.read_text(encoding="utf-8") for p in (ROOT / "tests" / "fixtures").iterdir()
    )
    for real in ("744000164246859", "5e4b0538-794a-4ab9-805c-e34669e0ec8c", "R9214", "d3bc1ced"):
        assert real not in fixtures


@pytest.mark.parametrize(
    ("website", "token", "slug", "expected"),
    [
        ("https://acme.example/", "acmeai", "acme-ai", True),
        ("https://www.langdock.com/", "langdock", "langdock", True),
        ("https://careers.deepl.com/", "DeepL", "deepl", True),
        ("https://example.com/", "langdock", "langdock", False),
        ("https://phish-login.example/", "adyen", "adyen", False),
    ],
)
def test_website_matches_board(website, token, slug, expected):
    assert issue_to_pr.website_matches_board(website, token, slug) is expected


def test_audit_summary_warns_on_domain_mismatch(tmp_path):
    body = issue_body(**{"Company Website": "https://totally-different.example"})
    result = process_issue(body, tmp_path, fetcher=fake_fetcher())
    assert (
        "⚠️ Reviewer check: website domain differs from ATS token — verify company identity "
        "before merging." in result.summary
    )


def test_audit_summary_no_warning_when_domain_matches(tmp_path):
    result = process_issue(issue_body(), tmp_path, fetcher=fake_fetcher())
    assert "Reviewer check" not in result.summary


def test_sync_workflow_stages_all_generated_docs():
    # Feeds and taxonomy are regenerated daily; leaving them unstaged would make the
    # bot's `git pull --rebase origin main` fail on a dirty working tree.
    sync = load_yaml(GITHUB / "workflows" / "sync-jobs.yml")
    script = "\n".join(step.get("run", "") for step in sync["jobs"]["sync"]["steps"])
    add_lines = [line.split() for line in script.splitlines() if line.strip().startswith("git add")]
    assert add_lines, "sync workflow must stage generated files"
    staged = {arg.rstrip("/") for line in add_lines for arg in line[2:] if not arg.startswith("-")}
    assert {"README.md", "data", "jobs"} <= staged
    assert "docs" in staged or {"docs/data", "docs/feeds", "docs/index.html"} <= staged
    assert script.index("git add") < script.index("git pull --rebase origin main")
