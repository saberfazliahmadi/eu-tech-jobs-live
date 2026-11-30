"""Live verification and discovery CLI for ATS boards.

Usage:
    python -m job_tracker.probe --verify-existing [--companies-dir companies]
    python -m job_tracker.probe --probe-candidates candidates.json [--write-dir companies]

Candidate file format (JSON array)::

    [
      {
        "slug": "acme",                      # required, registry slug
        "name": "Acme",                      # required
        "website": "https://acme.example",   # required when writing configs
        "hq_country": "Germany",             # required when writing configs
        "tokens": ["acme", "acmehq"],        # optional, defaults to [slug]
        "providers": ["greenhouse", "ashby"],# optional, defaults to all 5
        "visa_sponsorship": "unknown",       # optional, copied into written config
        "visa_notes": null,                  # optional
        "tags": ["ai"]                       # optional
      }
    ]

Probing tries every token on every provider, including Lever ``us``/``eu`` hosts and
Personio ``.de``/``.com`` domains, and reports the board with the most live jobs.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, get_args

from job_tracker.fetchers import (
    AshbyFetcher,
    BaseATSFetcher,
    FetchResult,
    GreenhouseFetcher,
    LeverFetcher,
    PersonioFetcher,
    SmartRecruitersFetcher,
    fetch_all_companies,
)
from job_tracker.models import ATSProvider, CompanyConfig
from job_tracker.registry import RegistryValidationError, load_companies, load_company_file

ALL_PROVIDERS: tuple[ATSProvider, ...] = get_args(ATSProvider)
PLACEHOLDER_WEBSITE = "https://example.com"
PLACEHOLDER_COUNTRY = "Remote (Europe)"


# --- Output helpers ------------------------------------------------------------------------


def _configure_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def format_table(headers: list[str], rows: list[list[Any]]) -> str:
    cells = [[str(h) for h in headers]] + [[("" if v is None else str(v)) for v in r] for r in rows]
    widths = [max(len(row[i]) for row in cells) for i in range(len(headers))]
    lines = []
    for index, row in enumerate(cells):
        lines.append("  ".join(value.ljust(widths[i]) for i, value in enumerate(row)).rstrip())
        if index == 0:
            lines.append("  ".join("-" * w for w in widths))
    return "\n".join(lines)


def _is_live(result: FetchResult, min_jobs: int) -> bool:
    health = result.health
    return health.status == "ok" and health.http_status == 200 and health.raw_jobs_count >= min_jobs


# --- Mode 1: verify existing registry ------------------------------------------------------


def verify_existing(
    companies_dir: Path, concurrency: int, min_jobs: int, dump_json: Path | None
) -> int:
    try:
        companies = load_companies(companies_dir)
    except RegistryValidationError as exc:
        print(f"Registry error: {exc}", file=sys.stderr)
        return 2

    started = time.perf_counter()
    results = asyncio.run(fetch_all_companies(companies, concurrency=concurrency))
    elapsed = time.perf_counter() - started

    rows = []
    for company, result in zip(companies, results, strict=True):
        h = result.health
        verdict = "OK" if _is_live(result, min_jobs) else "FAIL"
        rows.append(
            [
                verdict,
                company.slug,
                h.ats_provider,
                company.ats_token,
                h.http_status,
                h.raw_jobs_count,
                h.kept_jobs_count,
                h.error_message or "",
            ]
        )
    print(
        format_table(
            ["result", "slug", "provider", "token", "http", "raw", "parsed", "message"], rows
        )
    )

    live = [r for r in results if _is_live(r, min_jobs)]
    by_provider = Counter(c.ats_provider for c in companies)
    by_country = Counter(c.hq_country for c in companies)
    total_raw = sum(r.health.raw_jobs_count for r in results)
    total_parsed = sum(len(r.jobs) for r in results)
    print()
    print(
        f"Companies: {len(companies)} | live: {len(live)} | failing: {len(companies) - len(live)}"
    )
    print(f"Raw jobs: {total_raw} | parsed RawATSJob: {total_parsed} | runtime: {elapsed:.2f}s")
    print("By provider: " + ", ".join(f"{k}={v}" for k, v in sorted(by_provider.items())))
    print("By country:  " + ", ".join(f"{k}={v}" for k, v in by_country.most_common()))

    if dump_json is not None:
        payload = [
            {
                "health": r.health.model_dump(mode="json"),
                "jobs": [j.model_dump(mode="json", exclude={"description_plain"}) for j in r.jobs],
            }
            for r in results
        ]
        dump_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Dumped results to {dump_json}")

    return 0 if len(live) == len(companies) else 1


# --- Mode 1b: verify specific company files (CI for pull requests) -------------------------


def verify_files(files: list[Path], companies_dir: Path, concurrency: int, min_jobs: int) -> int:
    """Validate + live-probe only the given company files (e.g. those changed in a PR).

    The whole registry is loaded first so duplicate slugs / ATS targets are caught too.
    """
    try:
        load_companies(companies_dir)
        companies = [load_company_file(path) for path in files]
    except RegistryValidationError as exc:
        print(f"Registry error: {exc}", file=sys.stderr)
        return 2
    if not companies:
        print("No company files to verify.")
        return 0
    results = asyncio.run(fetch_all_companies(companies, concurrency=concurrency))
    rows = []
    failures = 0
    for path, result in zip(files, results, strict=True):
        h = result.health
        ok = _is_live(result, min_jobs)
        failures += not ok
        rows.append(
            ["OK" if ok else "FAIL", path.as_posix(), h.ats_provider, h.http_status,
             h.raw_jobs_count, h.error_message or ""]
        )  # fmt: skip
    print(format_table(["result", "file", "provider", "http", "raw", "message"], rows))
    if failures:
        print(
            f"\n{failures} company file(s) failed live verification "
            f"(need status ok, HTTP 200 and >= {min_jobs} job).",
            file=sys.stderr,
        )
        return 1
    return 0


# --- Mode 2: probe candidate tokens --------------------------------------------------------


@dataclass
class Candidate:
    slug: str
    name: str
    website: str | None
    hq_country: str | None
    tokens: list[str]
    providers: list[ATSProvider]
    extra: dict[str, Any] = field(default_factory=dict)


def load_candidates(path: Path) -> list[Candidate]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{path}: expected a JSON array of candidates")
    candidates = []
    for entry in data:
        providers = entry.get("providers") or list(ALL_PROVIDERS)
        unknown = set(providers) - set(ALL_PROVIDERS)
        if unknown:
            raise ValueError(f"{path}: unknown provider(s) {sorted(unknown)} for {entry['slug']}")
        candidates.append(
            Candidate(
                slug=entry["slug"],
                name=entry["name"],
                website=entry.get("website"),
                hq_country=entry.get("hq_country"),
                tokens=list(dict.fromkeys(entry.get("tokens") or [entry["slug"]])),
                providers=list(providers),
                extra={
                    k: entry[k]
                    for k in ("visa_sponsorship", "visa_notes", "tags", "english_friendly")
                    if k in entry
                },
            )
        )
    return candidates


def candidate_variants(candidate: Candidate) -> list[CompanyConfig]:
    """All (provider, token, region/tld) combinations worth probing for a candidate."""
    variants = []
    for provider in candidate.providers:
        for token in candidate.tokens:
            options: list[dict[str, str]] = [{}]
            if provider == "lever":
                options = [{"ats_region": "us"}, {"ats_region": "eu"}]
            elif provider == "personio":
                options = [{"personio_tld": "de"}, {"personio_tld": "com"}]
            for opt in options:
                variants.append(
                    CompanyConfig(
                        slug=candidate.slug,
                        name=candidate.name,
                        website=candidate.website or PLACEHOLDER_WEBSITE,
                        ats_provider=provider,
                        ats_token=token,
                        hq_country=candidate.hq_country or PLACEHOLDER_COUNTRY,
                        **opt,
                    )
                )
    return variants


def _variant_label(company: CompanyConfig) -> str:
    label = f"{company.ats_provider}:{company.ats_token}"
    if company.ats_provider == "lever":
        label += f"@{company.ats_region}"
    elif company.ats_provider == "personio":
        label += f".{company.personio_tld}"
    return label


def _probe_registry() -> dict[ATSProvider, BaseATSFetcher]:
    """Fetchers tuned for discovery: fewer retries, shorter backoff."""
    opts = {"max_retries": 1, "backoff_base": 0.5, "timeout": 15.0}
    return {
        "greenhouse": GreenhouseFetcher(**opts),
        "lever": LeverFetcher(**opts),
        "ashby": AshbyFetcher(**opts),
        "smartrecruiters": SmartRecruitersFetcher(**opts),
        "personio": PersonioFetcher(**opts),
    }


def build_company_json(candidate: Candidate, winner: CompanyConfig) -> dict[str, Any]:
    data: dict[str, Any] = {
        "slug": candidate.slug,
        "name": candidate.name,
        "website": candidate.website,
        "ats_provider": winner.ats_provider,
        "ats_token": winner.ats_token,
        "ats_region": winner.ats_region,
        "personio_tld": winner.personio_tld,
        "hq_country": candidate.hq_country,
        "visa_sponsorship": candidate.extra.get("visa_sponsorship", "unknown"),
        "visa_notes": candidate.extra.get("visa_notes"),
        "english_friendly": candidate.extra.get("english_friendly", True),
        "tags": candidate.extra.get("tags", []),
    }
    # Validate before writing so we never emit a broken registry file.
    CompanyConfig.model_validate(data)
    return data


def write_company_json(directory: Path, data: dict[str, Any]) -> Path:
    path = directory / f"{data['slug']}.json"
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    path.write_bytes(text.encode("utf-8"))
    return path


def probe_candidates(
    path: Path,
    concurrency: int,
    min_jobs: int,
    write_dir: Path | None,
    overwrite: bool,
) -> int:
    candidates = load_candidates(path)
    plan: list[tuple[Candidate, CompanyConfig]] = [
        (c, v) for c in candidates for v in candidate_variants(c)
    ]
    print(f"Probing {len(candidates)} candidate(s) across {len(plan)} board variant(s)...")
    started = time.perf_counter()
    results = asyncio.run(
        fetch_all_companies(
            [v for _, v in plan], concurrency=concurrency, registry=_probe_registry()
        )
    )
    elapsed = time.perf_counter() - started

    hits: dict[str, list[tuple[CompanyConfig, FetchResult]]] = {c.slug: [] for c in candidates}
    for (candidate, variant), result in zip(plan, results, strict=True):
        if _is_live(result, min_jobs):
            hits[candidate.slug].append((variant, result))

    rows = []
    found = 0
    written = 0
    for candidate in candidates:
        ranked = sorted(
            hits[candidate.slug], key=lambda h: h[1].health.raw_jobs_count, reverse=True
        )
        if not ranked:
            rows.append(["MISS", candidate.slug, "", "", ""])
            continue
        found += 1
        winner, best = ranked[0]
        others = ", ".join(f"{_variant_label(v)}={r.health.raw_jobs_count}" for v, r in ranked[1:])
        note = ""
        if write_dir is not None:
            target = write_dir / f"{candidate.slug}.json"
            if candidate.website is None or candidate.hq_country is None:
                note = "not written: website/hq_country missing"
            elif target.exists() and not overwrite:
                note = "exists"
            else:
                write_company_json(write_dir, build_company_json(candidate, winner))
                written += 1
                note = "written"
        rows.append(
            [
                "HIT",
                candidate.slug,
                _variant_label(winner),
                best.health.raw_jobs_count,
                (others + ("  " if others and note else "") + note).strip(),
            ]
        )

    print(format_table(["result", "slug", "best board", "jobs", "other hits / note"], rows))
    print()
    print(
        f"Found {found}/{len(candidates)} | written: {written} | "
        f"requests: {len(plan)} variants | runtime: {elapsed:.2f}s"
    )
    return 0


# --- CLI -----------------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m job_tracker.probe",
        description="Live-verify configured ATS boards or discover boards for candidates.",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--verify-existing", action="store_true", help="verify every companies/*.json board"
    )
    mode.add_argument(
        "--probe-candidates", type=Path, metavar="FILE", help="probe candidate tokens (JSON)"
    )
    mode.add_argument(
        "--verify-files",
        type=Path,
        nargs="+",
        metavar="FILE",
        help="validate + live-probe only these companies/*.json files (used by PR CI)",
    )
    parser.add_argument("--companies-dir", type=Path, default=Path("companies"))
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument(
        "--min-jobs", type=int, default=1, help="minimum raw jobs for a board to count as live"
    )
    parser.add_argument(
        "--dump-json", type=Path, help="(verify) write all fetched jobs + health to this file"
    )
    parser.add_argument(
        "--write-dir", type=Path, help="(probe) write a company JSON for every hit here"
    )
    parser.add_argument(
        "--overwrite", action="store_true", help="(probe) overwrite existing company files"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_stdout()
    args = build_parser().parse_args(argv)
    if args.verify_existing:
        return verify_existing(args.companies_dir, args.concurrency, args.min_jobs, args.dump_json)
    if args.verify_files:
        return verify_files(args.verify_files, args.companies_dir, args.concurrency, args.min_jobs)
    return probe_candidates(
        args.probe_candidates, args.concurrency, args.min_jobs, args.write_dir, args.overwrite
    )


if __name__ == "__main__":
    raise SystemExit(main())
