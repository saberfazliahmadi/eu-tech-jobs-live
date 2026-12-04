"""End-to-end daily sync: fetch -> filter -> data/*.json -> README, jobs/*.md, stats, docs.

Usage:
    python -m job_tracker.main                  # full run (network)
    python -m job_tracker.main --generate-only  # offline: rebuild artifacts from data/*.json
    python -m job_tracker.main --skip-generate  # fetch + filter only

See ``--help`` for all options (repo/site URLs, directories, freshness limits).
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from job_tracker.fetchers import FetchResult, fetch_all_companies
from job_tracker.filters.ghost_jobs import (
    DEFAULT_MAX_AGE_DAYS,
    DEFAULT_MAX_UPDATED_AGE_DAYS,
    DEFAULT_PRUNE_AFTER_DAYS,
    SeenLedger,
    clean_salary,
    dedupe_jobs,
    effective_published_at,
    evergreen_match,
    freshness_reason,
    make_fingerprint,
    normalize_title,
)
from job_tracker.filters.insights import extract_insights
from job_tracker.filters.language import LanguageVerdict, check_english_friendly
from job_tracker.filters.location import display_location, normalize_location
from job_tracker.filters.roles import classify_role, explain_role_rejection
from job_tracker.filters.seniority import classify_seniority
from job_tracker.generators import default_templates_dir, generate_all
from job_tracker.generators.common import SiteLinks, resolve_repo_url, resolve_site_url
from job_tracker.io_utils import write_json
from job_tracker.models import CompanyConfig, CompanySyncHealth, NormalizedJob, RawATSJob
from job_tracker.registry import RegistryValidationError, load_companies

JOBS_FILE = "jobs.json"
HEALTH_FILE = "sync_health.json"
LEDGER_FILE = "job_seen_history.json"

FUNNEL_STAGES = ("raw", "non_evergreen", "fresh", "europe", "english", "tech", "deduped")


@dataclass(frozen=True, slots=True)
class Rejection:
    stage: str  # gate that rejected the job: evergreen|freshness|europe|english|tech
    reason: str
    uid: str
    company_slug: str
    title: str
    location_raw: str


@dataclass(slots=True)
class PipelineResult:
    jobs: list[NormalizedJob]
    health: list[CompanySyncHealth]
    funnel: dict[str, int]
    rejections: list[Rejection] = field(default_factory=list)
    merged_duplicates: int = 0
    # English-titled European postings rejected only because the *description* required a
    # local language or was not written in English (Layer C of the English gate).
    hidden_local_lang_filtered: int = 0


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def process_jobs(
    companies: list[CompanyConfig],
    results: list[FetchResult],
    ledger: SeenLedger,
    now: datetime,
    *,
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
    max_updated_age_days: int = DEFAULT_MAX_UPDATED_AGE_DAYS,
) -> PipelineResult:
    """Run the full filtering funnel. Pure apart from mutating ``ledger``.

    Gate order: evergreen -> freshness -> Europe -> English -> tech role -> dedupe.
    The ledger records every *relevant* posting (passes evergreen/Europe/English/tech,
    regardless of age) so reposts and bumped dates keep their true first-seen date.
    """
    by_slug = {c.slug: c for c in companies}
    funnel = dict.fromkeys(FUNNEL_STAGES, 0)
    rejections: list[Rejection] = []
    kept: list[NormalizedJob] = []
    hidden_local_lang = 0

    for result in results:
        company = by_slug[result.health.company_slug]
        for raw in result.jobs:
            funnel["raw"] += 1
            uid = f"{company.slug}:{raw.ats_job_id}"

            def reject(
                stage: str,
                reason: str,
                raw: RawATSJob = raw,
                uid: str = uid,
                slug: str = company.slug,
            ) -> None:
                rejections.append(Rejection(stage, reason, uid, slug, raw.title, raw.location_raw))

            evergreen = evergreen_match(raw.title)
            location = normalize_location(
                raw.location_raw,
                raw.additional_locations,
                hq_country=company.hq_country,
                workplace_hint=raw.workplace_hint,
                title=raw.title,
            )
            role = classify_role(raw.title)
            language_cache: list[LanguageVerdict] = []

            def language_ok(
                raw: RawATSJob = raw, cache: list[LanguageVerdict] = language_cache
            ) -> LanguageVerdict:
                # The description scan is the most expensive check: run it lazily, once.
                if not cache:
                    cache.append(check_english_friendly(raw.title, raw.description_plain))
                return cache[0]

            first_seen = now
            if evergreen is None and location and role and language_ok().ok:
                fingerprint = make_fingerprint(
                    company.slug, normalize_title(raw.title), location[0]
                )
                first_seen = ledger.observe(uid, fingerprint, now)
            effective = effective_published_at(raw.published_at, first_seen)

            if evergreen:
                reject("evergreen", f"evergreen title '{evergreen}'")
                continue
            funnel["non_evergreen"] += 1

            stale = freshness_reason(
                effective,
                raw.date_precision,
                now,
                max_age_days=max_age_days,
                max_updated_age_days=max_updated_age_days,
            )
            if stale:
                reject("freshness", stale)
                continue
            funnel["fresh"] += 1

            if location is None:
                reject("europe", "no supported European location")
                continue
            funnel["europe"] += 1

            language = language_ok()
            if not language.ok:
                reject("english", language.reason or "not English-friendly")
                if check_english_friendly(raw.title).ok:
                    hidden_local_lang += 1
                continue
            funnel["english"] += 1

            if role is None:
                reject("tech", explain_role_rejection(raw.title))
                continue
            funnel["tech"] += 1

            country, additional, workplace = location
            insights = extract_insights(raw.title, raw.description_plain)
            ats_salary = clean_salary(raw.salary_hint)
            salary = ats_salary or insights.salary_range
            salary_source = "ats" if ats_salary else ("posting" if salary else None)
            kept.append(
                NormalizedJob(
                    uid=uid,
                    company_slug=company.slug,
                    company_name=company.name,
                    title=raw.title,
                    role_category=role,
                    seniority=classify_seniority(raw.title, raw.seniority_hint),
                    country=country,
                    additional_countries=additional,
                    location_raw=display_location(
                        raw.location_raw,
                        raw.additional_locations,
                        country=country,
                        hq_country=company.hq_country,
                    ),
                    workplace_type=workplace,
                    visa_sponsorship=company.visa_sponsorship,
                    salary_range=salary,
                    url=raw.url,
                    published_at=effective,
                    date_precision=raw.date_precision,
                    ats_provider=raw.ats_provider,
                    salary_source=salary_source,
                    visa_evidence=insights.visa_evidence,
                    relocation_support=insights.relocation_support,
                    language_check=(
                        "description_verified" if insights.has_description else "title_only"
                    ),
                    tech_tags=insights.tech_tags,
                    employment_type=raw.employment_type,
                )
            )

    deduped, merged = dedupe_jobs(kept)
    deduped.sort(key=lambda j: (-j.published_at.timestamp(), j.company_slug, j.title, j.uid))
    funnel["deduped"] = len(deduped)

    kept_per_company = Counter(j.company_slug for j in deduped)
    health = [
        r.health.model_copy(
            update={"kept_jobs_count": kept_per_company.get(r.health.company_slug, 0)}
        )
        for r in results
    ]
    health.sort(key=lambda h: h.company_slug)
    return PipelineResult(deduped, health, funnel, rejections, merged, hidden_local_lang)


# --- Output --------------------------------------------------------------------------------


def build_jobs_payload(result: PipelineResult, now: datetime, max_age_days: int) -> dict[str, Any]:
    return {
        "generated_at": _iso(now),
        "max_age_days": max_age_days,
        "total_jobs": len(result.jobs),
        "companies_synced": sum(1 for h in result.health if h.status == "ok"),
        "jobs": [job.model_dump(mode="json") for job in result.jobs],
    }


def build_health_payload(result: PipelineResult, now: datetime) -> dict[str, Any]:
    ok = sum(1 for h in result.health if h.status == "ok")
    return {
        "generated_at": _iso(now),
        "summary": {
            "companies_total": len(result.health),
            "companies_ok": ok,
            "companies_error": len(result.health) - ok,
            "raw_jobs": result.funnel["raw"],
            "kept_jobs": len(result.jobs),
            "hidden_local_lang_filtered": result.hidden_local_lang_filtered,
            "funnel": result.funnel,
        },
        "companies": [h.model_dump(mode="json") for h in result.health],
    }


def write_outputs(
    data_dir: Path,
    result: PipelineResult,
    ledger: SeenLedger,
    now: datetime,
    *,
    max_age_days: int,
    write_ledger: bool = True,
) -> None:
    write_json(data_dir / JOBS_FILE, build_jobs_payload(result, now, max_age_days))
    write_json(data_dir / HEALTH_FILE, build_health_payload(result, now))
    if write_ledger:
        write_json(data_dir / LEDGER_FILE, ledger.to_json(), sort_keys=True)


# --- Terminal summary ----------------------------------------------------------------------


def _counter_line(label: str, values: Iterable[str], limit: int | None = None) -> str:
    counts = Counter(values).most_common(limit)
    return f"{label:<15} " + ", ".join(f"{k}={v}" for k, v in counts)


def format_summary(result: PipelineResult, runtime_seconds: float) -> str:
    funnel = result.funnel
    labels = {
        "raw": "Raw",
        "non_evergreen": "Non-evergreen",
        "fresh": "Fresh",
        "europe": "Europe",
        "english": "English",
        "tech": "Tech",
        "deduped": "Deduped",
    }
    lines = ["Funnel:"]
    previous = None
    for stage in FUNNEL_STAGES:
        count = funnel[stage]
        drop = "" if previous is None else f"  (-{previous - count})"
        lines.append(f"  {labels[stage]:<14} {count:>6}{drop}")
        previous = count
    errors = [h for h in result.health if h.status == "error"]
    lines.append(
        f"Companies: {len(result.health)} | ok: {len(result.health) - len(errors)} | "
        f"errors: {len(errors)} | merged duplicates: {result.merged_duplicates} | "
        f"runtime: {runtime_seconds:.2f}s"
    )
    for h in errors:
        lines.append(f"  ERROR {h.company_slug}: {h.error_message}")
    jobs = result.jobs
    lines += [
        _counter_line("By country:", (j.country for j in jobs)),
        _counter_line("By role:", (j.role_category for j in jobs)),
        _counter_line("By seniority:", (j.seniority for j in jobs)),
        _counter_line("By workplace:", (j.workplace_type for j in jobs)),
        _counter_line("By provider:", (j.ats_provider for j in jobs)),
        _counter_line("Rejected by:", (r.stage for r in result.rejections)),
    ]
    return "\n".join(lines)


# --- CLI -----------------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m job_tracker.main",
        description="Fetch all ATS boards, filter to fresh English-friendly EU tech jobs, "
        "and write data/*.json.",
    )
    parser.add_argument("--companies-dir", type=Path, default=Path("companies"))
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--max-age-days", type=int, default=DEFAULT_MAX_AGE_DAYS)
    parser.add_argument(
        "--max-updated-age-days",
        type=int,
        default=DEFAULT_MAX_UPDATED_AGE_DAYS,
        help="max age for postings that only expose an updated_at date",
    )
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument(
        "--no-ledger-write",
        action="store_true",
        help="dry run for the ledger: read job_seen_history.json but do not update it",
    )
    parser.add_argument(
        "--repo-url",
        help="GitHub repo URL (default: $REPO_URL, then `git remote get-url origin`)",
    )
    parser.add_argument(
        "--site-url",
        help="GitHub Pages URL (default: $SITE_BASE_URL, then derived from the repo URL)",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path("."),
        help="where README.md, jobs/ and docs/ are written (default: current directory)",
    )
    parser.add_argument("--templates-dir", type=Path, default=None)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--generate-only",
        action="store_true",
        help="no network: regenerate README/jobs/stats/docs from existing data/*.json",
    )
    mode.add_argument(
        "--skip-generate",
        action="store_true",
        help="fetch + filter + write data/*.json only; do not regenerate Markdown/docs",
    )
    return parser


def _hq_countries(companies_dir: Path) -> dict[str, str]:
    try:
        return {c.slug: c.hq_country for c in load_companies(companies_dir)}
    except RegistryValidationError:
        return {}


def _generate(args: argparse.Namespace, hq_countries: dict[str, str]) -> None:
    repo_url = resolve_repo_url(args.repo_url)
    links = SiteLinks(repo_url=repo_url, site_url=resolve_site_url(repo_url, args.site_url))
    summary = generate_all(
        data_dir=args.data_dir,
        root=args.root,
        links=links,
        templates_dir=args.templates_dir or default_templates_dir(),
        hq_countries=hq_countries,
    )
    pruned = ", ".join(summary["removed"])
    removed = f" (pruned: {pruned})" if pruned else ""
    print(
        f"Generated: README.md ({summary['readme_bytes']:,} bytes), "
        f"{len(summary['pages'])} jobs/*.md pages{removed}, weekly_stats.json, "
        f"linkedin_weekly_digest.md, docs/data/*.json | site: {links.site_url}"
    )


def run(args: argparse.Namespace) -> int:
    started = time.perf_counter()
    if args.generate_only:
        if not (args.data_dir / JOBS_FILE).exists():
            print(f"--generate-only needs {args.data_dir / JOBS_FILE}", file=sys.stderr)
            return 2
        _generate(args, _hq_countries(args.companies_dir))
        print(f"Runtime: {time.perf_counter() - started:.2f}s (offline)")
        return 0
    try:
        companies = load_companies(args.companies_dir)
    except RegistryValidationError as exc:
        print(f"Registry error: {exc}", file=sys.stderr)
        return 2

    now = datetime.now(UTC)
    results = asyncio.run(fetch_all_companies(companies, concurrency=args.concurrency))
    ledger_path = args.data_dir / LEDGER_FILE
    ledger = SeenLedger.load(ledger_path)
    result = process_jobs(
        companies,
        results,
        ledger,
        now,
        max_age_days=args.max_age_days,
        max_updated_age_days=args.max_updated_age_days,
    )
    ledger.prune(now, DEFAULT_PRUNE_AFTER_DAYS)
    write_outputs(
        args.data_dir,
        result,
        ledger,
        now,
        max_age_days=args.max_age_days,
        write_ledger=not args.no_ledger_write,
    )
    if not args.skip_generate:
        _generate(args, {c.slug: c.hq_country for c in companies})
    print(format_summary(result, time.perf_counter() - started))
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")
    return run(build_parser().parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
