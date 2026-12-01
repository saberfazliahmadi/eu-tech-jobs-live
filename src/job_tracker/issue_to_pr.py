"""Turn an "Add a company" GitHub Issue Form into a verified ``companies/<slug>.json``.

Used by the label-gated ``issue-to-pr.yml`` workflow:

    python -m job_tracker.issue_to_pr --pr-body-out pr.md --error-out error.md

The issue body is read from ``$ISSUE_BODY`` (or ``--body-file``) - never interpolated into a
shell command. The board is live-probed before anything is written, ``visa_sponsorship`` is
always ``"unknown"`` (user claims are never trusted automatically), and a Markdown audit
summary (top locations + sample titles) is produced for the maintainer reviewing the PR.

Exit codes: 0 = company file written, 1 = rejected (reason in ``--error-out``), 2 = usage.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, get_args
from urllib.parse import parse_qs, urlsplit

from pydantic import ValidationError

from job_tracker.fetchers import FetchResult, fetch_all_companies
from job_tracker.generators.common import ats_label, slugify
from job_tracker.models import (
    SLUG_PATTERN,
    ATSProvider,
    CompanyConfig,
    SupportedCountry,
)
from job_tracker.registry import RegistryValidationError, load_companies, load_company_file

# Labels exactly as defined in .github/ISSUE_TEMPLATE/add-company.yml
FIELD_COMPANY = "Company Name"
FIELD_WEBSITE = "Company Website"
FIELD_ATS_URL = "Careers Page / ATS Board URL"
FIELD_PROVIDER = "ATS Provider"
FIELD_COUNTRY = "European HQ / Main Hiring Country"
FIELD_VISA = "Visa Sponsorship (optional)"
FIELD_NOTES = "Notes"

NO_RESPONSE = "_No response_"
REQUIRED_FIELDS = (FIELD_COMPANY, FIELD_WEBSITE, FIELD_ATS_URL, FIELD_COUNTRY)
SUPPORTED_COUNTRIES: tuple[str, ...] = get_args(SupportedCountry)
PROVIDER_NAMES: dict[str, ATSProvider] = {
    "greenhouse": "greenhouse",
    "lever": "lever",
    "ashby": "ashby",
    "smartrecruiters": "smartrecruiters",
    "personio": "personio",
}
_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
_HEADING = re.compile(r"^###\s+(.+?)\s*$")

Fetcher = Callable[[list[CompanyConfig]], Awaitable[list[FetchResult]]]


class IssueToPrError(Exception):
    """A user-facing reason why the issue could not be turned into a company file."""


# --- Issue Form parsing --------------------------------------------------------------------


def parse_issue_form(body: str) -> dict[str, str | None]:
    """Parse GitHub Issue Form markdown (``### Label`` + value blocks) into a dict.

    ``_No response_`` and empty sections become ``None``; multi-line values are kept.
    """
    fields: dict[str, str | None] = {}
    current: str | None = None
    lines: list[str] = []

    def flush() -> None:
        if current is None:
            return
        value = "\n".join(lines).strip()
        fields[current] = None if not value or value == NO_RESPONSE else value

    for raw_line in body.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        heading = _HEADING.match(raw_line)
        if heading:
            flush()
            current, lines = heading.group(1).strip(), []
        elif current is not None:
            lines.append(raw_line)
    flush()
    return fields


# --- ATS URL parsing -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AtsTarget:
    provider: ATSProvider
    token: str
    ats_region: str = "us"
    personio_tld: str = "de"


def _first_segment(path: str) -> str | None:
    segments = [s for s in path.split("/") if s]
    return segments[0] if segments else None


def _valid_token(token: str | None, url: str) -> str:
    if not token or not _TOKEN.match(token):
        raise IssueToPrError(f"Could not read a valid board token from `{url}`.")
    return token


def parse_ats_url(url: str) -> AtsTarget:
    """Extract provider + board token (+ Lever region / Personio TLD) from a careers URL."""
    text = (url or "").strip()
    if not text:
        raise IssueToPrError("The careers / ATS board URL is missing.")
    if "://" not in text:
        text = "https://" + text
    parts = urlsplit(text)
    if parts.scheme not in {"http", "https"}:
        raise IssueToPrError(f"Unsupported URL scheme in `{url}`.")
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]

    if host in {
        "boards.greenhouse.io",
        "job-boards.greenhouse.io",
        "job-boards.eu.greenhouse.io",
        "boards.eu.greenhouse.io",
    }:
        token = _first_segment(parts.path)
        if token == "embed":  # boards.greenhouse.io/embed/job_board?for=<token>
            token = (parse_qs(parts.query).get("for") or [None])[0]
        return AtsTarget("greenhouse", _valid_token(token, url))
    if host == "jobs.ashbyhq.com":
        return AtsTarget("ashby", _valid_token(_first_segment(parts.path), url))
    if host == "jobs.lever.co":
        return AtsTarget("lever", _valid_token(_first_segment(parts.path), url), ats_region="us")
    if host == "jobs.eu.lever.co":
        return AtsTarget("lever", _valid_token(_first_segment(parts.path), url), ats_region="eu")
    if host in {"jobs.smartrecruiters.com", "careers.smartrecruiters.com"}:
        return AtsTarget("smartrecruiters", _valid_token(_first_segment(parts.path), url))
    personio = re.fullmatch(r"([a-z0-9][a-z0-9-]*)\.jobs\.personio\.(de|com)", host)
    if personio:
        return AtsTarget(
            "personio", _valid_token(personio.group(1), url), personio_tld=personio.group(2)
        )
    raise IssueToPrError(
        f"`{url}` is not a supported public ATS board. Supported: Greenhouse "
        "(boards/job-boards.greenhouse.io), Lever (jobs.lever.co / jobs.eu.lever.co), Ashby "
        "(jobs.ashbyhq.com), SmartRecruiters (jobs.smartrecruiters.com) and Personio "
        "(<company>.jobs.personio.de / .com)."
    )


# --- Building & validating the company config ----------------------------------------------


def _require(fields: Mapping[str, str | None], name: str) -> str:
    value = fields.get(name)
    if not value:
        raise IssueToPrError(f"The required field **{name}** is empty.")
    return " ".join(value.split())


def _normalize_website(value: str) -> str:
    value = value.strip()
    return value if "://" in value else f"https://{value}"


def build_company(
    fields: Mapping[str, str | None], companies_dir: Path
) -> tuple[CompanyConfig, dict[str, Any]]:
    """Validate the form, check registry duplicates, return the config + its JSON dict."""
    missing = [f for f in REQUIRED_FIELDS if not fields.get(f)]
    if missing:
        raise IssueToPrError(
            "Missing required field(s): " + ", ".join(f"**{m}**" for m in missing) + "."
        )
    name = _require(fields, FIELD_COMPANY)
    target = parse_ats_url(_require(fields, FIELD_ATS_URL))

    declared = (fields.get(FIELD_PROVIDER) or "").strip().lower().replace(" ", "")
    if declared in PROVIDER_NAMES and PROVIDER_NAMES[declared] != target.provider:
        raise IssueToPrError(
            f"The selected ATS provider ({fields.get(FIELD_PROVIDER)}) does not match the URL, "
            f"which points to {ats_label(target.provider)}."
        )

    country = _require(fields, FIELD_COUNTRY)
    if country not in SUPPORTED_COUNTRIES:
        raise IssueToPrError(f"`{country}` is not a supported European country.")

    slug = slugify(name)
    if not re.fullmatch(SLUG_PATTERN, slug):
        raise IssueToPrError(f"Could not derive a valid slug from the company name `{name}`.")
    if (companies_dir / f"{slug}.json").exists():
        raise IssueToPrError(f"`companies/{slug}.json` already exists — this company is tracked.")
    try:
        existing = load_companies(companies_dir)
    except RegistryValidationError as exc:
        raise IssueToPrError(f"The existing registry is invalid: {exc}") from exc
    for company in existing:
        if (company.ats_provider, company.ats_token.lower()) == (
            target.provider,
            target.token.lower(),
        ):
            raise IssueToPrError(
                f"This {ats_label(target.provider)} board (`{target.token}`) is already tracked "
                f"as `companies/{company.slug}.json`."
            )

    data: dict[str, Any] = {
        "slug": slug,
        "name": name,
        "website": _normalize_website(_require(fields, FIELD_WEBSITE)),
        "ats_provider": target.provider,
        "ats_token": target.token,
        "ats_region": target.ats_region,
        "personio_tld": target.personio_tld,
        "hq_country": country,
        # Never trust user-submitted visa claims; a maintainer sets this with evidence.
        "visa_sponsorship": "unknown",
        "visa_notes": None,
        "english_friendly": True,
        "tags": [],
    }
    try:
        config = CompanyConfig.model_validate(data)
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()
        )
        raise IssueToPrError(f"The submitted values are invalid: {details}") from exc
    data["website"] = str(config.website)
    return config, data


async def _default_fetcher(companies: list[CompanyConfig]) -> list[FetchResult]:
    return await fetch_all_companies(companies, concurrency=1)


def probe_company(config: CompanyConfig, fetcher: Fetcher | None = None) -> FetchResult:
    """Live-probe the board; require status ok, HTTP 200 and at least one job."""
    result = asyncio.run((fetcher or _default_fetcher)([config]))[0]
    health = result.health
    if health.status != "ok" or health.http_status != 200:
        reason = health.error_message or f"HTTP {health.http_status}"
        raise IssueToPrError(
            f"The {ats_label(config.ats_provider)} board `{config.ats_token}` could not be "
            f"fetched ({reason}). Please double-check the careers URL."
        )
    if health.raw_jobs_count < 1:
        raise IssueToPrError(
            f"The {ats_label(config.ats_provider)} board `{config.ats_token}` is reachable but "
            "has 0 open jobs right now, so it cannot be verified. Please retry once it has "
            "live postings."
        )
    return result


def write_company_file(companies_dir: Path, data: Mapping[str, Any]) -> Path:
    path = companies_dir / f"{data['slug']}.json"
    text = json.dumps(dict(data), indent=2, ensure_ascii=False) + "\n"
    path.write_bytes(text.encode("utf-8"))
    load_company_file(path)  # must pass the same validation as the registry
    return path


# --- PR audit summary ----------------------------------------------------------------------

_MD_SPECIAL = re.compile(r"([\\`*_\[\]<>|~#])")


def _safe(text: Any) -> str:
    """Escape Markdown and neutralize @mentions in third-party / user-supplied text."""
    value = " ".join(str(text if text is not None else "").split())
    return _MD_SPECIAL.sub(r"\\\1", value).replace("@", "@​")


def _compact(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def website_matches_board(website: str, token: str, slug: str) -> bool:
    """Heuristic: does the website domain plausibly belong to the ATS board's company?

    ``acme.example`` matches token ``acmeai`` / slug ``acme-ai``; ``example.com`` vs
    ``langdock`` does not. Used only to warn the reviewer, never to reject.
    """
    host = (urlsplit(website).hostname or "").casefold()
    labels = [label for label in host.split(".") if label not in {"www", "jobs", "careers"}]
    if len(labels) < 2:
        return False
    name = _compact(labels[-2])
    candidates = {_compact(token), _compact(slug)}
    return bool(name) and any(
        len(name) >= 3 and (name in c or (len(c) >= 3 and c in name)) for c in candidates if c
    )


def render_audit_summary(
    config: CompanyConfig,
    result: FetchResult,
    *,
    issue_number: int | None,
    issue_author: str | None,
    notes: str | None = None,
    visa_claim: str | None = None,
) -> str:
    jobs = result.jobs
    health = result.health
    locations = Counter(j.location_raw for j in jobs).most_common(5)
    titles = [j.title for j in jobs[:5]]
    lines = [
        f"## Add company: {_safe(config.name)}",
        "",
        "Generated automatically from the company request issue and **live-verified** "
        "against the public ATS board. Please review before merging.",
        "",
        "### ✅ Verified ATS board",
        "",
        "| Field | Value |",
        "|:--|:--|",
        f"| Company file | `companies/{config.slug}.json` |",
        f"| ATS provider | {ats_label(config.ats_provider)} |",
        f"| Board token | `{config.ats_token}` |",
    ]
    if config.ats_provider == "lever":
        lines.append(f"| Lever region | `{config.ats_region}` |")
    if config.ats_provider == "personio":
        lines.append(f"| Personio domain | `.jobs.personio.{config.personio_tld}` |")
    lines += [
        f"| HTTP status | {health.http_status} |",
        f"| Raw jobs found | **{health.raw_jobs_count}** |",
        f"| HQ country | {_safe(config.hq_country)} |",
        f"| Website | {config.website} |",
        "| Visa sponsorship | `unknown` (set manually only with public evidence) |",
        "",
    ]
    if not website_matches_board(str(config.website), config.ats_token, config.slug):
        lines += [
            "> ⚠️ Reviewer check: website domain differs from ATS token — verify company "
            "identity before merging.",
            "",
        ]
    lines += [
        "### 📍 Top 5 raw locations on this board",
        "",
        "_Check these first: a namesake company in the US or elsewhere shows up here immediately._",
        "",
    ]
    lines += [f"{i}. {_safe(loc)} — {count} job(s)" for i, (loc, count) in enumerate(locations, 1)]
    lines += ["", "### 🧾 5 sample job titles", ""]
    lines += [f"- {_safe(title)}" for title in titles]
    lines += ["", "### 🔍 Maintainer checklist", ""]
    lines += [
        "- [ ] Locations and titles belong to the requested company (no namesake board)",
        "- [ ] Company is a reputable tech / AI employer hiring in Europe",
        "- [ ] `hq_country` is correct",
        "- [ ] Visa status reviewed (stays `unknown` unless publicly evidenced)",
        "- [ ] Mark this draft as ready, then let CI live-probe it",
    ]
    if visa_claim and visa_claim.strip().lower() not in {"unknown", "", NO_RESPONSE.lower()}:
        lines += [
            "",
            f"> ℹ️ The requester selected visa sponsorship: _{_safe(visa_claim)}_. "
            "It was **not** applied automatically.",
        ]
    if notes:
        lines += ["", "### 📝 Requester notes", "", f"> {_safe(notes)}"]
    footer = []
    if issue_author:
        footer.append(f"Requested by @{issue_author}.")
    if issue_number:
        footer.append(f"Closes #{issue_number}")
    if footer:
        lines += ["", "---", "", " ".join(footer)]
    return "\n".join(lines) + "\n"


def render_error_comment(reason: str, issue_author: str | None) -> str:
    greeting = f"Thanks @{issue_author}! " if issue_author else "Thanks! "
    return (
        f"{greeting}This request could not be turned into a pull request automatically:\n\n"
        f"> {reason}\n\n"
        "Please edit the issue (for example the careers / ATS board URL) and a maintainer can "
        "re-apply the `create-pr` label to retry. Supported boards: Greenhouse, Lever, Ashby, "
        "SmartRecruiters and Personio public job boards.\n"
    )


# --- Orchestration & CLI -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class IssueToPrResult:
    config: CompanyConfig
    path: Path
    summary: str


def process_issue(
    body: str,
    companies_dir: Path,
    *,
    issue_number: int | None = None,
    issue_author: str | None = None,
    fetcher: Fetcher | None = None,
) -> IssueToPrResult:
    fields = parse_issue_form(body)
    config, data = build_company(fields, companies_dir)
    result = probe_company(config, fetcher)
    path = write_company_file(companies_dir, data)
    summary = render_audit_summary(
        config,
        result,
        issue_number=issue_number,
        issue_author=issue_author,
        notes=fields.get(FIELD_NOTES),
        visa_claim=fields.get(FIELD_VISA),
    )
    return IssueToPrResult(config, path, summary)


def _write_github_outputs(values: Mapping[str, str]) -> None:
    target = os.environ.get("GITHUB_OUTPUT")
    if not target:
        return
    with open(target, "a", encoding="utf-8", newline="\n") as handle:
        for key, value in values.items():
            handle.write(f"{key}={value}\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m job_tracker.issue_to_pr",
        description="Verify an 'Add a company' issue and write companies/<slug>.json.",
    )
    parser.add_argument("--body-file", type=Path, help="read the issue body from this file")
    parser.add_argument(
        "--body-env", default="ISSUE_BODY", help="env var holding the body (default ISSUE_BODY)"
    )
    parser.add_argument("--issue-number", type=int, default=None)
    parser.add_argument("--issue-author", default=None)
    parser.add_argument("--companies-dir", type=Path, default=Path("companies"))
    parser.add_argument("--pr-body-out", type=Path, help="write the PR audit summary here")
    parser.add_argument("--error-out", type=Path, help="write a polite issue comment on failure")
    return parser


def main(argv: list[str] | None = None, *, fetcher: Fetcher | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    issue_number = args.issue_number
    if issue_number is None and os.environ.get("ISSUE_NUMBER", "").isdigit():
        issue_number = int(os.environ["ISSUE_NUMBER"])
    issue_author = args.issue_author or os.environ.get("ISSUE_AUTHOR") or None
    if issue_author and not re.fullmatch(r"[A-Za-z0-9-]{1,39}(\[bot\])?", issue_author):
        issue_author = None

    if args.body_file:
        body = args.body_file.read_text(encoding="utf-8")
    else:
        body = os.environ.get(args.body_env, "")
    if not body.strip():
        print("No issue body provided (use --body-file or $ISSUE_BODY).", file=sys.stderr)
        return 2

    try:
        outcome = process_issue(
            body,
            args.companies_dir,
            issue_number=issue_number,
            issue_author=issue_author,
            fetcher=fetcher,
        )
    except IssueToPrError as exc:
        reason = str(exc)
        print(f"Rejected: {reason}", file=sys.stderr)
        if args.error_out:
            args.error_out.write_text(render_error_comment(reason, issue_author), encoding="utf-8")
        return 1

    if args.pr_body_out:
        args.pr_body_out.write_text(outcome.summary, encoding="utf-8")
    else:
        print(outcome.summary)
    _write_github_outputs(
        {
            "slug": outcome.config.slug,
            "file": outcome.path.as_posix(),
            "provider": outcome.config.ats_provider,
        }
    )
    print(f"Wrote {outcome.path.as_posix()}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
